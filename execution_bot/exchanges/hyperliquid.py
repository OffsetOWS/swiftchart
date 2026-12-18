from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
import hashlib
import math
from typing import Any

import httpx

from execution_bot.config import get_execution_settings
from execution_bot.exchanges.base import ExecutionExchange
from execution_bot.models import Candle, ExecutionPlan, MarketSnapshot
from execution_bot.portfolios import PortfolioSpec
from execution_bot.testnet_guard import validate_signing_config, validate_testnet_endpoint

TIMEFRAME_TO_HL = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "2h": "1h",
    "4h": "4h",
    "1d": "1d",
}


def round_hyperliquid_price(price: float, sz_decimals: int) -> float:
    """Round price to Hyperliquid's 5 significant figures and max (6 - sz_decimals) decimals."""
    if not math.isfinite(price) or price <= 0:
        raise ValueError(f"Invalid Hyperliquid price: {price}")
    max_decimals = max(0, 6 - int(sz_decimals))
    # Integer prices are always valid regardless of sig figs
    if price >= 100_000:
        return float(round(price))
    # 5 significant figures
    magnitude = math.floor(math.log10(abs(price)))
    sig_decimals = max(0, 4 - magnitude)
    decimals = min(max_decimals, sig_decimals)
    quant = Decimal("1") if decimals <= 0 else Decimal("1").scaleb(-decimals)
    return float(Decimal(str(price)).quantize(quant, rounding=ROUND_HALF_UP))


class HyperliquidExecutionExchange(ExecutionExchange):
    """Testnet-only Hyperliquid execution adapter with subaccount routing, L2 spread, precision & SL recovery."""

    name = "hyperliquid"

    def __init__(self, *, portfolio_spec: PortfolioSpec | None = None) -> None:
        self.settings = get_execution_settings()
        self.portfolio_spec = portfolio_spec
        # Hard testnet-only enforcement at instantiation — rejects mainnet unconditionally
        self.base_url = validate_testnet_endpoint(
            self.settings.execution_network,
            self.settings.effective_hyperliquid_base_url,
        )

    async def _post_info(self, payload: dict) -> dict | list:
        async def request() -> dict | list:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(f"{self.base_url}/info", json=payload)
                response.raise_for_status()
                return response.json()

        return await self._retry_async(request)

    async def _retry_async(self, operation, attempts: int = 3):
        last_error: Exception | None = None
        for index in range(attempts):
            try:
                return await operation()
            except Exception as exc:
                last_error = exc
                if index == attempts - 1:
                    break
                await asyncio.sleep(1 + index)
        raise RuntimeError(f"Hyperliquid connection failed after {attempts} attempts: {last_error}") from last_error

    async def _retry_thread(self, operation, attempts: int = 3):
        async def call():
            return await asyncio.to_thread(operation)

        return await self._retry_async(call, attempts=attempts)

    async def get_market_snapshot(self, symbol: str, timeframe: str, limit: int = 120) -> MarketSnapshot:
        coin = symbol.upper().replace("USDT", "")
        interval = TIMEFRAME_TO_HL.get(timeframe.lower(), "15m")
        interval_minutes = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}[interval]
        now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
        start_ms = now_ms - limit * interval_minutes * 60 * 1000
        rows = await self._post_info(
            {"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": start_ms, "endTime": now_ms}}
        )
        candles = [
            Candle(
                timestamp=datetime.fromtimestamp(row["t"] / 1000, tz=timezone.utc),
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row.get("v", 0)),
            )
            for row in rows
        ]
        bid = ask = mark_price = None
        # Real L2 orderbook best bid/ask for genuine spread validation
        try:
            book = await self._post_info({"type": "l2Book", "coin": coin})
            levels = book.get("levels") if isinstance(book, dict) else None
            if isinstance(levels, list) and len(levels) >= 2 and levels[0] and levels[1]:
                bid = float(levels[0][0]["px"])
                ask = float(levels[1][0]["px"])
                if bid > 0 and ask > 0:
                    mark_price = (bid + ask) / 2.0
        except Exception:
            pass
        if mark_price is None:
            try:
                mids = await self._post_info({"type": "allMids"})
                if isinstance(mids, dict) and coin in mids:
                    mark_price = float(mids[coin])
            except Exception:
                pass
        return MarketSnapshot(
            candles=candles,
            bid=bid,
            ask=ask,
            mark_price=mark_price,
            perp_volume_24h=await self._perp_volume_24h(coin),
        )

    async def _perp_volume_24h(self, coin: str) -> float | None:
        try:
            data = await self._post_info({"type": "metaAndAssetCtxs"})
        except Exception:
            return None
        if not isinstance(data, list) or len(data) < 2:
            return None
        universe = data[0].get("universe", []) if isinstance(data[0], dict) else []
        contexts = data[1] if isinstance(data[1], list) else []
        for index, item in enumerate(universe):
            if str(item.get("name", "")).upper() != coin.upper():
                continue
            context = contexts[index] if index < len(contexts) and isinstance(contexts[index], dict) else {}
            try:
                return float(context.get("dayNtlVlm"))
            except (TypeError, ValueError):
                return None
        return None

    async def place_order(self, plan: ExecutionPlan) -> dict:
        # Re-verify testnet guard before any order submission
        validate_testnet_endpoint(self.settings.execution_network, self.base_url)
        if not self.settings.live_enabled:
            return {"id": f"paper-hl-{plan.portfolio_id}-{plan.symbol}", "status": "paper", "message": "Live mode is disabled."}
        return await self._run_live_order(plan)

    async def _exchange_position_size(self, coin: str) -> float:
        """Query live exchange signed position size for `coin` (0.0 when flat)."""
        summary = await self.account_summary()
        for pos in summary.get("positions", []):
            if str(pos.get("coin") or "").upper() == coin.upper():
                return float(pos.get("size") or 0.0)
        return 0.0

    async def _oracle_price(self, coin: str) -> tuple[float | None, int]:
        """Return (oraclePx, szDecimals) from metaAndAssetCtxs."""
        try:
            data = await self._post_info({"type": "metaAndAssetCtxs"})
            if isinstance(data, list) and len(data) >= 2:
                universe = data[0].get("universe", []) if isinstance(data[0], dict) else []
                contexts = data[1] if isinstance(data[1], list) else []
                for i, item in enumerate(universe):
                    if str(item.get("name", "")).upper() == coin.upper():
                        ora = float(contexts[i].get("oraclePx")) if i < len(contexts) and contexts[i].get("oraclePx") else None
                        return ora, int(item.get("szDecimals", 4))
        except Exception:
            pass
        return None, 4

    async def close_position(self, symbol: str, size: float, *, max_attempts: int = 3) -> dict:
        """Exchange-confirmed position closure handling oracle rejections, partial fills, GTC fallback, and retry exhaustion.

        NEVER reports `closed=True` / `status='filled'` unless exchange state confirms `abs(szi) == 0`.
        """
        validate_testnet_endpoint(self.settings.execution_network, self.base_url)
        if not self.settings.live_enabled:
            return {"id": f"paper-hl-close-{symbol}", "status": "paper", "closed": True, "remaining_size": 0.0, "size": size}

        coin = symbol.upper().replace("USDT", "")
        exchange = self._signed_exchange()
        attempts_log: list[dict[str, Any]] = []
        last_oid: str | None = None
        last_fill_px: float | None = None

        # Step 1: Try oracle-safe market_close with progressive slippage, verifying live remaining size after each attempt
        slips = (0.005, 0.01, 0.02)[:max_attempts]
        for slip in slips:
            remaining_signed = await self._exchange_position_size(coin)
            remaining = abs(remaining_signed)
            if remaining <= 1e-12:
                return {
                    "id": last_oid or f"hl-close-{coin}-{int(datetime.now(timezone.utc).timestamp())}",
                    "status": "filled",
                    "closed": True,
                    "remaining_size": 0.0,
                    "fill_price": last_fill_px,
                    "attempts": attempts_log,
                }
            req_sz = min(remaining, abs(float(size))) if size > 0 else remaining
            try:
                result = await self._retry_thread(lambda s=slip, sz=req_sz: exchange.market_close(coin, sz=sz, slippage=s), attempts=1)
                fill = self._filled_status(result)
                if fill is not None:
                    last_oid = str(fill.get("oid") or last_oid or "")
                    last_fill_px = float(fill.get("avgPx") or fill.get("px") or 0)
                attempts_log.append({"type": "market_close", "slippage": slip, "req_sz": req_sz, "filled": fill is not None})
            except Exception as exc:
                attempts_log.append({"type": "market_close", "slippage": slip, "req_sz": req_sz, "error": str(exc)})

            # Re-verify actual live exchange position (catches partial fills & silent non-fills!)
            post_signed = await self._exchange_position_size(coin)
            if abs(post_signed) <= 1e-12:
                return {
                    "id": last_oid or f"hl-close-{coin}-{int(datetime.now(timezone.utc).timestamp())}",
                    "status": "filled",
                    "closed": True,
                    "remaining_size": 0.0,
                    "fill_price": last_fill_px,
                    "attempts": attempts_log,
                }

        # Step 2: Oracle-rejection / retry-exhaustion fallback — place reduce_only GTC at closest oracle-allowed band
        remaining_signed = await self._exchange_position_size(coin)
        remaining = abs(remaining_signed)
        resting_oid = None
        if remaining > 1e-12:
            oracle_px, sz_dec = await self._oracle_price(coin)
            if oracle_px and oracle_px > 0:
                is_buy_to_close = remaining_signed < 0
                band_px = round_hyperliquid_price(oracle_px * (1.025 if is_buy_to_close else 0.975), sz_dec)
                try:
                    gtc_res = await self._retry_thread(
                        lambda: exchange.order(
                            coin, is_buy_to_close, remaining, band_px, {"limit": {"tif": "Gtc"}}, reduce_only=True
                        ),
                        attempts=1,
                    )
                    resting_oid = self._resting_oid(gtc_res)
                    attempts_log.append({"type": "oracle_band_gtc", "px": band_px, "sz": remaining, "oid": resting_oid})
                except Exception as exc:
                    attempts_log.append({"type": "oracle_band_gtc", "px": band_px, "sz": remaining, "error": str(exc)})

        final_remaining = abs(await self._exchange_position_size(coin))
        if final_remaining <= 1e-12:
            return {
                "id": str(resting_oid or last_oid or f"hl-close-{coin}"),
                "status": "filled",
                "closed": True,
                "remaining_size": 0.0,
                "fill_price": last_fill_px,
                "attempts": attempts_log,
            }

        # NEVER claim closed when exchange still reports open size!
        return {
            "id": str(resting_oid or last_oid or f"hl-unclosed-{coin}"),
            "status": "unclosed_requires_intervention",
            "closed": False,
            "remaining_size": final_remaining,
            "resting_reduce_only_oid": resting_oid,
            "attempts": attempts_log,
        }

    async def cancel_open_orders(self, symbol: str | None = None) -> dict:
        validate_testnet_endpoint(self.settings.execution_network, self.base_url)
        if not self.settings.live_enabled:
            return {"status": "paper", "cancelled": 0}
        address = self._account_address()
        if not address:
            return {"status": "skipped", "cancelled": 0}
        coin_filter = symbol.upper().replace("USDT", "") if symbol else None
        open_orders = await self._load_open_orders(address)
        exchange = self._signed_exchange()
        cancelled = 0
        for order in open_orders:
            coin = str(order.get("coin") or "")
            oid = order.get("oid")
            if coin_filter and coin.upper() != coin_filter:
                continue
            if oid is None:
                continue
            try:
                await self._retry_thread(lambda c=coin, o=int(oid): exchange.cancel(c, o))
                cancelled += 1
            except Exception:
                continue
        return {"status": "cancelled", "cancelled": cancelled}

    def _signed_exchange(self):
        # Hard testnet-only check before constructing signing client
        validate_testnet_endpoint(self.settings.execution_network, self.base_url)
        from eth_account import Account
        from hyperliquid.exchange import Exchange

        raw_key = (
            self.portfolio_spec.signing_key
            if self.portfolio_spec and self.portfolio_spec.signing_key
            else (self.settings.testnet_api_private_key or self.settings.effective_hyperliquid_signing_secret)
        )
        raw_acct = (
            self.portfolio_spec.account_address
            if self.portfolio_spec and self.portfolio_spec.account_address
            else self.settings.effective_hyperliquid_wallet_address
        )
        raw_vault = self.portfolio_spec.vault_address if self.portfolio_spec else None

        secret, acct_addr, vault_addr = validate_signing_config(
            private_key=raw_key,
            account_address=raw_acct,
            vault_address=raw_vault,
        )
        wallet = Account.from_key(secret)
        return Exchange(
            wallet,
            base_url=self.base_url,
            account_address=acct_addr or None,
            vault_address=vault_addr or None,
            timeout=20,
        )

    async def _verify_exchange_leverage(self, coin: str, expected_leverage: int) -> int:
        """Query Hyperliquid Testnet activeAssetData to verify leverage was applied before entry."""
        address = self._account_address()
        if not address:
            raise RuntimeError("Cannot verify exchange leverage: Hyperliquid wallet address is not configured.")
        data = await self._post_info({"type": "activeAssetData", "user": address, "coin": coin})
        if not isinstance(data, dict):
            raise RuntimeError(f"Invalid activeAssetData response while verifying {coin} leverage: {data}")
        lev_obj = data.get("leverage")
        actual: int | None = None
        if isinstance(lev_obj, dict) and lev_obj.get("value") is not None:
            actual = int(round(float(lev_obj["value"])))
        elif isinstance(lev_obj, (int, float)):
            actual = int(round(float(lev_obj)))
        if actual is None:
            raise RuntimeError(f"Exchange did not return active leverage for {coin}: {data}")
        if actual != int(expected_leverage):
            raise RuntimeError(
                f"Exchange leverage mismatch for {coin}: expected {expected_leverage}x, exchange reports {actual}x."
            )
        return actual

    @staticmethod
    def _validate_leverage_response(result: Any, coin: str, leverage: int) -> None:
        if isinstance(result, dict):
            status = str(result.get("status") or "").lower()
            if status == "err" or result.get("error"):
                raise RuntimeError(f"Hyperliquid rejected update_leverage({leverage}x) for {coin}: {result}")
            resp = result.get("response")
            if isinstance(resp, dict) and resp.get("type") == "error":
                raise RuntimeError(f"Hyperliquid rejected update_leverage({leverage}x) for {coin}: {result}")

    async def _run_live_order(self, plan: ExecutionPlan) -> dict:
        coin = plan.symbol.upper().replace("USDT", "")
        exchange = self._signed_exchange()
        hard_cap = 3 if plan.portfolio_id != "default" else int(self.settings.max_leverage)
        max_lev = min(hard_cap, int(self.settings.max_leverage))
        leverage = int(round(plan.leverage))
        if leverage < 1 or leverage > max_lev:
            raise RuntimeError(f"Refusing order for {coin}: leverage {leverage}x is outside allowed range 1x-{max_lev}x.")
        leverage_result = await self._retry_thread(lambda: exchange.update_leverage(leverage, coin, is_cross=True))
        self._validate_leverage_response(leverage_result, coin, leverage)
        verified_leverage = await self._verify_exchange_leverage(coin, leverage)
        is_buy = plan.side.value == "BUY"
        size, sz_decimals = self._round_size_with_decimals(exchange, coin, plan.position_size)
        if size <= 0:
            raise RuntimeError(f"Calculated {coin} order size is below Hyperliquid minimum precision.")

        signal_key = f"{plan.portfolio_id}:{plan.signal.signal_id or plan.signal.pair}:{plan.signal.created_at.isoformat()}"
        order_result = await self._retry_thread(
            lambda: exchange.market_open(
                coin, is_buy, sz=size, slippage=0.01, cloid=self._cloid(signal_key, "entry")
            )
        )
        fill = self._filled_status(order_result)
        if fill is None:
            raise RuntimeError(f"Hyperliquid entry order was not filled: {order_result}")

        fill_price = float(fill.get("avgPx") or fill.get("px") or plan.entry)
        entry_oid = fill.get("oid")
        stop_px = round_hyperliquid_price(plan.stop_loss, sz_decimals)

        stop_result: dict[str, Any] | None = None
        stop_oid: int | str | None = None
        stop_error: str | None = None
        try:
            stop_result = await self._retry_thread(
                lambda: exchange.order(
                    coin,
                    not is_buy,
                    size,
                    stop_px,
                    order_type={"trigger": {"triggerPx": stop_px, "isMarket": True, "tpsl": "sl"}},
                    reduce_only=True,
                    cloid=self._cloid(signal_key, "stop"),
                )
            )
            stop_oid = self._resting_oid(stop_result)
        except Exception as exc:
            stop_error = str(exc)

        tp_results: list[dict[str, Any]] = []
        tp_oids: list[int | str] = []
        if stop_oid is not None:
            remaining = size
            for index, target in enumerate(plan.take_profits):
                if index == len(plan.take_profits) - 1:
                    tp_size = remaining
                else:
                    tp_size, _ = self._round_size_with_decimals(exchange, coin, size * float(target["close_percent"]) / 100)
                    remaining, _ = self._round_size_with_decimals(exchange, coin, max(0.0, remaining - tp_size))
                if tp_size <= 0:
                    continue
                target_px = round_hyperliquid_price(float(target["target"]), sz_decimals)
                result = await self._retry_thread(
                    lambda target_px=target_px, tp_size=tp_size, index=index: exchange.order(
                        coin,
                        not is_buy,
                        tp_size,
                        target_px,
                        order_type={"trigger": {"triggerPx": target_px, "isMarket": True, "tpsl": "tp"}},
                        reduce_only=True,
                        cloid=self._cloid(signal_key, f"tp{index + 1}"),
                    )
                )
                tp_results.append(result)
                oid = self._resting_oid(result)
                if oid is not None:
                    tp_oids.append(oid)

        verified_orders = await self._verify_protection_orders(coin, stop_oid, tp_oids)
        filled_at = datetime.now(timezone.utc).isoformat()

        # Emergency handling: if protective stop is NOT active on exchange, immediately close position!
        if not verified_orders["stop_loss_active"]:
            emergency_close = await self._emergency_close_unprotected(exchange, coin, size)
            return {
                "id": str(entry_oid or f"hl-emg-{coin}-{int(datetime.now(timezone.utc).timestamp())}"),
                "status": "emergency_closed",
                "mode": "live",
                "portfolio_id": plan.portfolio_id,
                "coin": coin,
                "is_buy": is_buy,
                "size": size,
                "leverage": leverage,
                "fill_price": fill_price,
                "filled_at": filled_at,
                "stop_loss": stop_px,
                "stop_error": stop_error,
                "verification": {**verified_orders, "emergency_closed": True},
                "emergency_close_result": emergency_close,
                "message": "Protective stop failed verification; position was immediately emergency-closed.",
            }

        return {
            "id": str(entry_oid or f"hl-live-{coin}-{int(datetime.now(timezone.utc).timestamp())}"),
            "status": "filled" if verified_orders["all_protection_active"] else "protection_incomplete",
            "mode": "live",
            "portfolio_id": plan.portfolio_id,
            "coin": coin,
            "is_buy": is_buy,
            "size": size,
            "leverage": verified_leverage,
            "required_margin": plan.required_margin,
            "risk_amount": plan.risk_amount,
            "leverage_reason": plan.leverage_reason,
            "fill_price": fill_price,
            "filled_at": filled_at,
            "stop_loss": stop_px,
            "take_profits": plan.take_profits,
            "stop_order_id": stop_oid,
            "tp_order_ids": tp_oids,
            "verification": {
                "order_placed": True,
                "fill_received": True,
                "leverage_verified": True,
                "stop_loss_active": verified_orders["stop_loss_active"],
                "tp_orders_active": verified_orders["tp_orders_active"],
                "all_protection_active": verified_orders["all_protection_active"],
            },
            "leverage_result": leverage_result,
            "order_result": order_result,
            "stop_result": stop_result,
            "tp_results": tp_results,
            "message": "Testnet order filled and exchange-native SL/TP trigger orders verified.",
        }

    async def _emergency_close_unprotected(self, exchange, coin: str, size: float) -> dict:
        close_res = None
        close_err = None
        try:
            close_res = await self.close_position(f"{coin}USDT", size)
        except Exception as exc:
            close_err = str(exc)
        if close_res and close_res.get("closed"):
            try:
                await self.cancel_open_orders(coin)
            except Exception:
                pass
        return {
            "closed": bool(close_res and close_res.get("closed")) and close_err is None,
            "remaining_size": (close_res or {}).get("remaining_size"),
            "resting_reduce_only_oid": (close_res or {}).get("resting_reduce_only_oid"),
            "result": close_res,
            "error": close_err,
        }

    async def sync_account_balance(self) -> float | None:
        summary = await self.account_summary()
        balance = summary.get("balance")
        return float(balance) if balance is not None else None

    async def account_summary(self) -> dict:
        address = self._account_address()
        if not address:
            return {}

        def load_state():
            from hyperliquid.info import Info

            info = Info(self.base_url, skip_ws=True, timeout=20)
            return info.user_state(address)

        state = await self._retry_thread(load_state)
        margin = state.get("marginSummary") or state.get("crossMarginSummary") or {}
        positions = []
        total_unrealized = 0.0
        total_notional = 0.0
        for item in state.get("assetPositions", []):
            position = item.get("position", {})
            size = float(position.get("szi") or 0)
            if abs(size) > 0:
                upnl = float(position.get("unrealizedPnl") or 0)
                entry_px = float(position.get("entryPx") or 0)
                pos_val = abs(float(position.get("positionValue") or (size * entry_px)))
                total_unrealized += upnl
                total_notional += pos_val
                lev_info = position.get("leverage")
                pos_lev = float(lev_info.get("value")) if isinstance(lev_info, dict) and lev_info.get("value") is not None else None
                positions.append(
                    {
                        "coin": position.get("coin"),
                        "size": size,
                        "entry": entry_px,
                        "position_value": round(pos_val, 2),
                        "leverage": pos_lev,
                        "unrealized_pnl": upnl,
                    }
                )
        account_val = float(margin["accountValue"]) if margin.get("accountValue") is not None else None
        total_margin_used = float(margin.get("totalMarginUsed") or 0.0)
        raw_withdrawable = state.get("withdrawable")
        if raw_withdrawable is not None:
            available_margin = float(raw_withdrawable)
        elif account_val is not None:
            available_margin = max(0.0, account_val - total_margin_used)
        else:
            available_margin = None
        return {
            "balance": account_val,
            "available_margin": available_margin,
            "total_margin_used": round(total_margin_used, 6),
            "total_notional_exposure": round(total_notional, 2),
            "unrealized_pnl": round(total_unrealized, 6),
            "mtm_equity": account_val,
            "positions": positions,
        }

    async def recent_fills(self, symbol: str, start_time_ms: int) -> list[dict]:
        address = self._account_address()
        if not address:
            return []
        coin = symbol.upper().replace("USDT", "")

        def load_fills():
            from hyperliquid.info import Info

            info = Info(self.base_url, skip_ws=True, timeout=20)
            return info.user_fills_by_time(address, start_time=start_time_ms)

        fills = await self._retry_thread(load_fills)
        return [fill for fill in fills if fill.get("coin") == coin]

    async def _load_open_orders(self, address: str) -> list[dict]:
        def load_orders():
            from hyperliquid.info import Info

            info = Info(self.base_url, skip_ws=True, timeout=20)
            return info.frontend_open_orders(address)

        return await self._retry_thread(load_orders)

    def _account_address(self) -> str | None:
        # Always query master or subaccount address (never API wallet address)
        if self.portfolio_spec:
            return self.portfolio_spec.vault_address or self.portfolio_spec.account_address or None
        if self.settings.effective_hyperliquid_wallet_address:
            return self.settings.effective_hyperliquid_wallet_address
        return None

    async def _verify_protection_orders(self, coin: str, stop_oid: int | str | None, tp_oids: list[int | str]) -> dict[str, bool]:
        address = self._account_address()
        if not address:
            return {"stop_loss_active": False, "tp_orders_active": False, "all_protection_active": False}

        open_orders = await self._load_open_orders(address)
        active_oids = {str(order.get("oid")) for order in open_orders if order.get("coin") == coin and order.get("reduceOnly")}
        stop_active = stop_oid is not None and str(stop_oid) in active_oids
        tp_active = bool(tp_oids) and all(str(oid) in active_oids for oid in tp_oids)
        return {"stop_loss_active": stop_active, "tp_orders_active": tp_active, "all_protection_active": stop_active and tp_active}

    def _filled_status(self, result: dict) -> dict | None:
        for status in self._statuses(result):
            fill = status.get("filled") if isinstance(status, dict) else None
            if fill:
                return fill
            error = status.get("error") if isinstance(status, dict) else None
            if error:
                raise RuntimeError(f"Hyperliquid order rejected: {error}")
        return None

    def _resting_oid(self, result: dict) -> int | str | None:
        for status in self._statuses(result):
            if not isinstance(status, dict):
                continue
            resting = status.get("resting")
            if resting and resting.get("oid") is not None:
                return resting["oid"]
            filled = status.get("filled")
            if filled and filled.get("oid") is not None:
                return filled["oid"]
            error = status.get("error")
            if error:
                raise RuntimeError(f"Hyperliquid protective order rejected: {error}")
        return None

    def _statuses(self, result: dict) -> list[dict]:
        response = result.get("response") if isinstance(result, dict) else None
        data = response.get("data") if isinstance(response, dict) else None
        statuses = data.get("statuses") if isinstance(data, dict) else None
        return statuses if isinstance(statuses, list) else []

    def _cloid(self, signal_key: str, label: str):
        from hyperliquid.utils.types import Cloid

        digest = hashlib.sha256(f"swiftchart:{signal_key}:{label}".encode("utf-8")).digest()[:16]
        return Cloid.from_int(int.from_bytes(digest, "big"))

    def _round_size_with_decimals(self, exchange, coin: str, size: float) -> tuple[float, int]:
        asset = exchange.info.name_to_asset(coin)
        decimals = int(exchange.info.asset_to_sz_decimals[asset])
        quant = Decimal("1") if decimals <= 0 else Decimal("1").scaleb(-decimals)
        rounded = Decimal(str(size)).quantize(quant, rounding=ROUND_DOWN)
        return float(rounded), decimals

    def _round_size(self, exchange, coin: str, size: float) -> float:
        rounded, _ = self._round_size_with_decimals(exchange, coin, size)
        return rounded
