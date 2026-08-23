from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import json
from typing import Any, Awaitable, Callable

import numpy as np
import pandas as pd
from pydantic import BaseModel

from app.config import SUPPORTED_TIMEFRAMES, get_settings
from app.forex.config import SUPPORTED_FOREX_PAIRS, normalize_forex_timeframe
from app.forex.currency_strength import get_currency_strength_snapshot, normalize_strength_horizon
from app.forex.market_data import get_forex_market_data_service
from app.forex.models import DISPLAY_ACTIVE_FOREX_STATUSES
from app.forex.pair_analysis import build_pair_chart_analysis, pair_chart_higher_timeframe
from app.forex.storage import get_signal as get_forex_signal
from app.forex.storage import list_signals
from app.models.schemas import RiskSettings
from app.services.market_data import get_candles_cached, get_markets_cached
from app.services.scanner import read_cached_top_ideas
from app.services.trade_history import (
    get_trade_history,
    list_active_crypto_trades,
    query_trade_history,
)
from app.services.volume_profile import calculate_volume_profile
from app.strategy.trade_ideas import _risk_size
from app.trading_agent.scope import (
    ensure_supported_crypto,
    is_allowed_crypto_record,
    normalize_crypto_asset,
    record_symbol,
)


TOOLSET_NAME = "swiftchart_readonly"


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _jsonable(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    if pd.isna(value) if not isinstance(value, (str, bytes)) else False:
        return None
    return value


def tool_result(value: Any) -> str:
    return json.dumps(_jsonable(value), ensure_ascii=False, default=str)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], Awaitable[Any]]

    @property
    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class SwiftChartReadOnlyTools:
    """Adapter over existing SwiftChart services; no execution methods are exposed."""

    async def scan_forex(self, args: dict[str, Any]) -> dict[str, Any]:
        symbol = "".join(character for character in str(args.get("symbol") or "").upper() if character.isalnum())
        if symbol and symbol not in SUPPORTED_FOREX_PAIRS:
            raise ValueError(f"Unsupported Forex pair: {symbol}")
        timeframe = args.get("timeframe")
        normalized = normalize_forex_timeframe(timeframe) if timeframe else None
        limit = min(50, max(1, int(args.get("limit", 10))))
        signals = list_signals(
            DISPLAY_ACTIVE_FOREX_STATUSES,
            limit=500 if symbol else limit,
            timeframe=normalized,
        )
        if symbol:
            signals = [signal for signal in signals if record_symbol(signal).upper() == symbol][:limit]
        return {
            "market_type": "forex",
            "symbol": symbol or None,
            "mode": "persisted_read_only",
            "signals": signals,
            "count": len(signals),
            "note": "Returns the latest persisted scanner output and never runs or queues the Forex scanner.",
        }

    async def scan_crypto(self, args: dict[str, Any]) -> dict[str, Any]:
        requested_symbol = args.get("symbol")
        requested_asset = ensure_supported_crypto(requested_symbol) if requested_symbol else None
        exchange = str(args.get("exchange") or get_settings().default_exchange).lower()
        timeframe = str(args.get("timeframe") or get_settings().default_timeframe).lower()
        if timeframe not in SUPPORTED_TIMEFRAMES:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        result = read_cached_top_ideas(exchange, timeframe)
        ideas = [item for item in result.get("ideas", []) if is_allowed_crypto_record(item)]
        pending_setups = [item for item in result.get("pending_setups", []) if is_allowed_crypto_record(item)]
        if requested_asset:
            ideas = [item for item in ideas if normalize_crypto_asset(record_symbol(item)) == requested_asset]
            pending_setups = [
                item for item in pending_setups if normalize_crypto_asset(record_symbol(item)) == requested_asset
            ]
        return {
            "market_type": "crypto",
            "exchange": exchange,
            "timeframe": timeframe,
            "symbol": requested_asset,
            "ideas": ideas,
            "pending_setups": pending_setups,
            "message": result.get("message"),
            "scan_stats": {
                "valid_setups": len(ideas),
                "pending_setups": len(pending_setups),
            },
            "refreshing": result.get("refreshing", False),
            "scope": "BTC, ETH, and HYPE only",
        }

    async def get_signal(self, args: dict[str, Any]) -> dict[str, Any]:
        signal_id = str(args.get("signal_id") or "").strip()
        if not signal_id:
            raise ValueError("signal_id is required")
        forex = get_forex_signal(signal_id)
        if forex is not None:
            return {"market_type": "forex", "signal": forex}
        try:
            crypto = get_trade_history(int(signal_id))
        except ValueError:
            crypto = None
        if crypto is not None:
            ensure_supported_crypto(record_symbol(crypto))
        return {
            "market_type": "crypto",
            "signal": crypto,
            "found": crypto is not None,
        }

    async def get_market_snapshot(self, args: dict[str, Any]) -> dict[str, Any]:
        symbol = "".join(character for character in str(args.get("symbol") or "").upper() if character.isalnum())
        if not symbol:
            raise ValueError("symbol is required")
        market_type = str(args.get("market_type") or ("forex" if symbol in SUPPORTED_FOREX_PAIRS else "crypto")).lower()
        if market_type not in {"crypto", "forex"}:
            raise ValueError(f"Unsupported market type: {market_type}")
        if market_type == "forex":
            pair = SUPPORTED_FOREX_PAIRS.get(symbol)
            if pair is None:
                raise ValueError("Unsupported Forex pair")
            timeframe = normalize_forex_timeframe(str(args.get("timeframe") or "1H"))
            if timeframe not in {"1H", "4H", "1D"}:
                raise ValueError("Forex snapshot timeframe must be 1H, 4H, or 1D")
            service = get_forex_market_data_service()
            frame = await service.completed_candles(pair, timeframe, limit=240)
            higher_timeframe = pair_chart_higher_timeframe(timeframe)
            higher = (
                await service.completed_candles(pair, higher_timeframe, limit=240)
                if higher_timeframe
                else None
            )
            return {
                "market_type": "forex",
                "snapshot": build_pair_chart_analysis(pair, timeframe, frame, higher),
            }

        asset = ensure_supported_crypto(symbol)
        exchange = str(args.get("exchange") or get_settings().default_exchange).lower()
        timeframe = str(args.get("timeframe") or get_settings().default_timeframe).lower()
        if timeframe not in SUPPORTED_TIMEFRAMES:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        normalized_symbol = f"{asset}USDT"
        candles = await get_candles_cached(exchange, normalized_symbol, timeframe, 240)
        market = next(
            (
                item
                for item in await get_markets_cached(exchange)
                if str(item.get("symbol", "")).upper() == normalized_symbol
            ),
            None,
        )
        return {
            "market_type": "crypto",
            "exchange": exchange,
            "symbol": normalized_symbol,
            "timeframe": timeframe,
            "market": market,
            "latest_candle": candles.tail(1).to_dict("records")[0] if not candles.empty else None,
            "recent_candles": candles.tail(20).to_dict("records"),
        }

    async def get_currency_strength(self, args: dict[str, Any]) -> dict[str, Any]:
        horizon = normalize_strength_horizon(str(args.get("horizon") or "24H"))
        return await get_currency_strength_snapshot(horizon)

    async def get_volume_profile(self, args: dict[str, Any]) -> dict[str, Any]:
        symbol = "".join(character for character in str(args.get("symbol") or "").upper() if character.isalnum())
        rows = min(100, max(8, int(args.get("rows", 24))))
        value_area_percent = float(args.get("value_area_percent", 70))
        if not symbol:
            raise ValueError("symbol is required")
        market_type = str(args.get("market_type") or ("forex" if symbol in SUPPORTED_FOREX_PAIRS else "crypto")).lower()
        if market_type not in {"crypto", "forex"}:
            raise ValueError(f"Unsupported market type: {market_type}")
        if market_type == "forex":
            pair = SUPPORTED_FOREX_PAIRS.get(symbol)
            if pair is None:
                raise ValueError("Unsupported Forex pair")
            timeframe = normalize_forex_timeframe(str(args.get("timeframe") or "1H"))
            frame = await get_forex_market_data_service().completed_candles(pair, timeframe, limit=240)
            minimum_tick = pair.pip_size / 10
        else:
            asset = ensure_supported_crypto(symbol)
            exchange = str(args.get("exchange") or get_settings().default_exchange).lower()
            timeframe = str(args.get("timeframe") or get_settings().default_timeframe).lower()
            normalized_symbol = f"{asset}USDT"
            frame = await get_candles_cached(exchange, normalized_symbol, timeframe, 240)
            minimum_tick = float(args["minimum_tick"]) if args.get("minimum_tick") is not None else None
            symbol = normalized_symbol
        return {
            "market_type": market_type,
            "symbol": symbol,
            "timeframe": timeframe,
            **calculate_volume_profile(
                frame,
                rows=rows,
                minimum_tick=minimum_tick,
                value_area_percent=value_area_percent,
            ),
            "informational_only": True,
        }

    async def get_active_trades(self, args: dict[str, Any]) -> dict[str, Any]:
        market_type = str(args.get("market_type") or "all").lower()
        if market_type not in {"all", "crypto", "forex"}:
            raise ValueError(f"Unsupported market type: {market_type}")
        symbol = "".join(character for character in str(args.get("symbol") or "").upper() if character.isalnum())
        effective_market_type = market_type
        crypto_asset: str | None = None
        if symbol:
            if market_type == "forex" or (market_type == "all" and symbol in SUPPORTED_FOREX_PAIRS):
                if symbol not in SUPPORTED_FOREX_PAIRS:
                    raise ValueError(f"Unsupported Forex pair: {symbol}")
                effective_market_type = "forex"
            else:
                crypto_asset = ensure_supported_crypto(symbol)
                effective_market_type = "crypto"
        limit = min(100, max(1, int(args.get("limit", 25))))
        result: dict[str, Any] = {"market_type": market_type}
        if effective_market_type in {"all", "crypto"}:
            crypto = list_active_crypto_trades(
                exchange=str(args.get("exchange") or "all"),
                limit=100,
            )
            crypto = [item for item in crypto if is_allowed_crypto_record(item)]
            if crypto_asset:
                crypto = [item for item in crypto if normalize_crypto_asset(record_symbol(item)) == crypto_asset]
            result["crypto"] = crypto[:limit]
        if effective_market_type in {"all", "forex"}:
            forex = list_signals(DISPLAY_ACTIVE_FOREX_STATUSES, limit=500 if symbol else limit)
            if symbol:
                forex = [item for item in forex if record_symbol(item).upper() == symbol]
            result["forex"] = forex[:limit]
        return result

    async def get_trade_history(self, args: dict[str, Any]) -> dict[str, Any]:
        market_type = str(args.get("market_type") or "all").lower()
        if market_type not in {"all", "crypto", "forex"}:
            raise ValueError(f"Unsupported market type: {market_type}")
        limit = min(100, max(1, int(args.get("limit", 20))))
        symbol = "".join(character for character in str(args.get("symbol") or "").upper() if character.isalnum())
        effective_market_type = market_type
        crypto_asset: str | None = None
        if symbol:
            if market_type == "forex" or (market_type == "all" and symbol in SUPPORTED_FOREX_PAIRS):
                if symbol not in SUPPORTED_FOREX_PAIRS:
                    raise ValueError(f"Unsupported Forex pair: {symbol}")
                effective_market_type = "forex"
            else:
                crypto_asset = ensure_supported_crypto(symbol)
                effective_market_type = "crypto"
        filters = {
            key: args.get(key)
            for key in ("timeframe", "exchange", "direction", "status", "result", "date_from", "date_to")
            if args.get(key) not in (None, "", "all")
        }
        result: dict[str, Any] = {"market_type": market_type}
        if effective_market_type in {"all", "crypto"}:
            crypto_filters = dict(filters)
            if crypto_asset:
                crypto_filters["symbol"] = f"{crypto_asset}USDT"
            crypto_page = query_trade_history(crypto_filters, page=1, limit=250, sort="desc")
            records = [item for item in crypto_page.get("records", []) if is_allowed_crypto_record(item)]
            if crypto_asset:
                records = [item for item in records if normalize_crypto_asset(record_symbol(item)) == crypto_asset]
            records = records[:limit]
            result["crypto"] = {**crypto_page, "records": records, "total": len(records), "pages": 1 if records else 0}
        if effective_market_type in {"all", "forex"}:
            timeframe = args.get("timeframe")
            normalized_timeframe = normalize_forex_timeframe(timeframe) if timeframe else None
            forex = list_signals(None, limit=500, timeframe=normalized_timeframe)
            if symbol:
                forex = [item for item in forex if record_symbol(item).upper() == symbol]
            if args.get("direction") not in (None, "", "all"):
                direction = str(args["direction"]).upper()
                forex = [item for item in forex if str(getattr(item, "direction", "")).upper().endswith(direction)]
            if args.get("status") not in (None, "", "all"):
                status = str(args["status"]).upper()
                forex = [item for item in forex if str(getattr(item, "status", "")).upper().endswith(status)]
            result["forex"] = {"records": forex[:limit], "total": len(forex), "limit": limit}
        return result

    async def calculate_risk(self, args: dict[str, Any]) -> dict[str, Any]:
        account_size = float(args["account_size"])
        risk_percent = float(args["risk_percent"])
        entry = float(args["entry"])
        stop_loss = float(args["stop_loss"])
        if account_size <= 0 or entry <= 0 or stop_loss <= 0 or entry == stop_loss:
            raise ValueError("account_size, entry, and stop_loss must be positive and entry must differ from stop_loss")
        settings = RiskSettings(
            account_size=account_size,
            risk_per_trade_pct=risk_percent,
            min_rr=get_settings().default_min_rr,
            max_open_trades=get_settings().default_max_open_trades,
            preferred_timeframe=str(args.get("timeframe") or get_settings().default_timeframe),
        )
        position_size, risk_amount = _risk_size(settings, entry, stop_loss)
        return {
            "account_size": account_size,
            "risk_percent": risk_percent,
            "risk_amount": risk_amount,
            "entry": entry,
            "stop_loss": stop_loss,
            "stop_distance": abs(entry - stop_loss),
            "position_size_units": position_size,
            "notional_value": round(position_size * entry, 2),
            "read_only": True,
            "note": "Calculation only; no order was or can be submitted.",
        }

    def specs(self) -> list[ToolSpec]:
        market_properties = {
            "market_type": {"type": "string", "enum": ["crypto", "forex"]},
            "symbol": {"type": "string"},
            "timeframe": {"type": "string"},
            "exchange": {"type": "string", "default": "hyperliquid"},
        }
        object_schema = lambda properties, required=None: {
            "type": "object",
            "properties": properties,
            "required": required or [],
            "additionalProperties": False,
        }
        return [
            ToolSpec("scan_forex", "Read the latest persisted SwiftChart Forex scanner results for any supported pair. Does not run a scan or queue Telegram alerts.", object_schema({"symbol": {"type": "string"}, "timeframe": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}), self.scan_forex),
            ToolSpec("scan_crypto", "Read the existing SwiftChart crypto scanner cache for BTC, ETH, or HYPE only, without starting a scan, persistence, alerts, or execution dispatch.", object_schema({"symbol": {"type": "string", "description": "BTC, ETH, or HYPE only"}, "exchange": {"type": "string"}, "timeframe": {"type": "string"}}), self.scan_crypto),
            ToolSpec("get_signal", "Get a persisted SwiftChart Forex signal or an allowlisted BTC/ETH/HYPE crypto signal by ID.", object_schema({"signal_id": {"type": "string"}}, ["signal_id"]), self.get_signal),
            ToolSpec("get_market_snapshot", "Get a read-only SwiftChart market snapshot from existing market-data and pair-analysis services.", object_schema(market_properties, ["symbol"]), self.get_market_snapshot),
            ToolSpec("get_currency_strength", "Get the existing OANDA-based SwiftChart currency-strength snapshot.", object_schema({"horizon": {"type": "string", "enum": ["4H", "24H", "7D"], "default": "24H"}}), self.get_currency_strength),
            ToolSpec("get_volume_profile", "Calculate the informational SwiftChart V2 volume profile from read-only candle data.", object_schema({**market_properties, "rows": {"type": "integer", "minimum": 8, "maximum": 100}, "minimum_tick": {"type": "number", "exclusiveMinimum": 0}, "value_area_percent": {"type": "number", "minimum": 50, "maximum": 95}}, ["symbol"]), self.get_volume_profile),
            ToolSpec("get_active_trades", "List active persisted Forex and allowlisted BTC/ETH/HYPE trade ideas. This cannot open, modify, or close trades.", object_schema({"market_type": {"type": "string", "enum": ["all", "crypto", "forex"], "default": "all"}, "symbol": {"type": "string"}, "exchange": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}), self.get_active_trades),
            ToolSpec("get_trade_history", "Query persisted Forex and allowlisted BTC/ETH/HYPE trade history without updating outcomes.", object_schema({"market_type": {"type": "string", "enum": ["all", "crypto", "forex"], "default": "all"}, "symbol": {"type": "string"}, "timeframe": {"type": "string"}, "exchange": {"type": "string"}, "direction": {"type": "string"}, "status": {"type": "string"}, "result": {"type": "string"}, "date_from": {"type": "string"}, "date_to": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}), self.get_trade_history),
            ToolSpec("calculate_risk", "Use SwiftChart's existing risk-size calculation. Calculation only; never submits an order.", object_schema({"account_size": {"type": "number", "exclusiveMinimum": 0}, "risk_percent": {"type": "number", "exclusiveMinimum": 0, "maximum": 20}, "entry": {"type": "number", "exclusiveMinimum": 0}, "stop_loss": {"type": "number", "exclusiveMinimum": 0}, "timeframe": {"type": "string"}}, ["account_size", "risk_percent", "entry", "stop_loss"]), self.calculate_risk),
        ]
