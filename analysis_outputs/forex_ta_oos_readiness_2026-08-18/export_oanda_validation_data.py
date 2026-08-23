from __future__ import annotations

import asyncio
import json
from dataclasses import asdict

from app.forex.config import ForexPairConfig, SUPPORTED_FOREX_PAIRS
from app.forex.oanda import OANDA_INSTRUMENTS, OandaForexProvider


REQUIRED_PAIRS = (
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "NZDUSD",
    "USDCHF", "EURGBP", "EURJPY", "GBPJPY", "AUDJPY", "EURAUD", "XAUUSD",
)
TIMEFRAMES = {"1H": 1200, "4H": 800, "1D": 600}
VALIDATION_ONLY = {
    "AUDJPY": ForexPairConfig("AUDJPY", "AUD/JPY", 0.01, ("Tokyo", "London"), 3.0, 5, 75),
    "EURAUD": ForexPairConfig("EURAUD", "EUR/AUD", 0.0001, ("London", "Tokyo"), 3.0, 5, 75),
}


async def main() -> None:
    OANDA_INSTRUMENTS.update({"AUDJPY": "AUD_JPY", "EURAUD": "EUR_AUD"})
    provider = OandaForexProvider()
    if not provider.configured:
        raise RuntimeError("OANDA is not configured")
    payload: dict[str, object] = {
        "provider": "oanda",
        "environment": provider.environment,
        "pairs": {},
    }
    universe = tuple(dict.fromkeys((*REQUIRED_PAIRS, *SUPPORTED_FOREX_PAIRS)))
    for symbol in universe:
        pair = SUPPORTED_FOREX_PAIRS.get(symbol) or VALIDATION_ONLY[symbol]
        pair_payload = {"config": asdict(pair), "timeframes": {}}
        for timeframe, limit in TIMEFRAMES.items():
            frame = await provider.candles(pair, timeframe, limit)
            pair_payload["timeframes"][timeframe] = [
                {
                    "timestamp": row.timestamp.isoformat(),
                    "open": float(row.open),
                    "high": float(row.high),
                    "low": float(row.low),
                    "close": float(row.close),
                    "volume": float(row.volume),
                    "complete": True,
                }
                for row in frame.itertuples()
            ]
        payload["pairs"][symbol] = pair_payload
    print(json.dumps(payload, separators=(",", ":")))


if __name__ == "__main__":
    asyncio.run(main())
