from datetime import datetime, timezone
import asyncio
import logging
from time import monotonic

import httpx
import pandas as pd

from app.config import get_settings
from app.exchanges import hl_budget
from app.exchanges.base import ExchangeClient, MarketDataUnavailable


TIMEFRAME_TO_HL = {
    "30m": "30m",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "6h": "4h",
    "8h": "8h",
    "12h": "12h",
    "1d": "1d",
}


class HyperliquidClient(ExchangeClient):
    name = "hyperliquid"

    def __init__(self) -> None:
        self.base_url = get_settings().hyperliquid_base_url.rstrip("/")

    async def _post_info(self, payload: dict, *, attempts: int = 3) -> dict | list:
        async with httpx.AsyncClient(timeout=20) as client:
            for attempt in range(max(1, attempts)):
                delay = hl_budget.backoff(attempt)
                queued = monotonic()
                try:
                    async with hl_budget.admission(payload):
                        sent = monotonic()
                        # Refresh both ends after queueing, preserving the requested range.
                        if payload["type"] == "candleSnapshot":
                            req = payload["req"]
                            span = req["endTime"] - req["startTime"]
                            end = int(datetime.now(timezone.utc).timestamp() * 1000)
                            req.update(startTime=end-span, endTime=end)
                        response = await client.post(f"{self.base_url}/info", json=payload)
                        if response.status_code == 429:
                            delay = hl_budget.backoff(attempt, response.headers.get("Retry-After"), floor=5)
                            await hl_budget.defer(delay)
                        logging.getLogger(__name__).info(
                            "HL request=%s status=%d attempt=%d queue=%.3f provider=%.3f retry=%.3f",
                            payload.get("req", {}).get("coin") or payload.get("coin") or payload["type"], response.status_code,
                            attempt+1, sent-queued, monotonic()-sent,
                            delay if (response.status_code == 429 or response.status_code >= 500)
                            and attempt+1 < attempts and delay <= 60 else 0)
                        response.raise_for_status()
                        return response.json()
                except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as exc:
                    if isinstance(exc, httpx.HTTPStatusError):
                        status = exc.response.status_code
                        if status != 429 and status < 500:
                            raise
                    if attempt + 1 >= attempts or delay > 60:
                        raise MarketDataUnavailable("Hyperliquid temporarily unavailable") from exc
                    await asyncio.sleep(delay)

    async def get_markets(self) -> list[dict]:
        data = await self._post_info({"type": "metaAndAssetCtxs"})
        if isinstance(data, list) and len(data) >= 2:
            universe = data[0].get("universe", []) if isinstance(data[0], dict) else []
            asset_contexts = data[1] if isinstance(data[1], list) else []
        else:
            meta = data if isinstance(data, dict) else {}
            universe = meta.get("universe", [])
            asset_contexts = []
        markets = []
        for index, item in enumerate(universe):
            context = asset_contexts[index] if index < len(asset_contexts) and isinstance(asset_contexts[index], dict) else {}
            markets.append(
                {
                    "symbol": f"{item['name']}USDT",
                    "base_asset": item["name"],
                    "quote_asset": "USDT",
                    "exchange": self.name,
                    "active": not item.get("isDelisted", False),
                    "szDecimals": item.get("szDecimals"),
                    "volume": context.get("dayNtlVlm"),
                    "perpVolume24h": context.get("dayNtlVlm"),
                }
            )
        return markets

    async def get_candles(self, symbol: str, timeframe: str, limit: int = 300) -> pd.DataFrame:
        raw_symbol = symbol.strip()
        coin = raw_symbol[:-4] if raw_symbol.upper().endswith("USDT") else raw_symbol
        interval = TIMEFRAME_TO_HL.get(timeframe.lower(), "4h")
        now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
        interval_minutes = {"30m": 30, "1h": 60, "2h": 120, "4h": 240, "8h": 480, "12h": 720, "1d": 1440}[interval]
        start_ms = now_ms - limit * interval_minutes * 60 * 1000
        payload = {
            "type": "candleSnapshot",
            "req": {"coin": coin, "interval": interval, "startTime": start_ms, "endTime": now_ms},
        }
        rows = await self._post_info(payload, attempts=get_settings().hyperliquid_candle_fetch_attempts)
        if not isinstance(rows, list):
            raise ValueError("Unexpected candle snapshot response")
        if not rows:
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
        df = pd.DataFrame(rows)
        df = df.rename(columns={"t": "timestamp", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"}).copy()
        df.loc[:, "timestamp"] = df["timestamp"].apply(lambda value: datetime.fromtimestamp(value / 1000, tz=timezone.utc))
        for column in ["open", "high", "low", "close", "volume"]:
            df.loc[:, column] = pd.to_numeric(df[column], errors="coerce")
        result = df[["timestamp", "open", "high", "low", "close", "volume"]].dropna()
        if result.empty:
            raise ValueError("Candle snapshot contained no valid rows")
        result.attrs["source_snapshot"] = {"provider": "hyperliquid", "request": payload, "candles": rows}
        return result
