from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import re
from time import monotonic
from typing import Any, Awaitable, Callable

from app.trading_agent.grok import needs_current_context
from app.trading_agent.response_context import FULL_ANALYSIS_PATTERN, detect_market


logger = logging.getLogger("swiftchart.trading_agent.timing")


@dataclass(frozen=True)
class FastPathRoute:
    intent: str
    tools: frozenset[str]
    needs_news: bool = False
    bypass_hermes: bool = True


def route_request(message: str) -> FastPathRoute:
    text = (message or "").strip().lower()
    if FULL_ANALYSIS_PATTERN.search(text):
        return FastPathRoute("full_analysis", frozenset(), needs_current_context(text), False)
    if re.search(r"\b(active|open)\s+trades?\b|^active trades?$", text):
        return FastPathRoute("active_trades", frozenset({"get_active_trades"}))
    if re.search(r"\b(best|top|find)\b.*\bforex\b.*\b(setup|signal|trade)", text):
        return FastPathRoute("best_forex", frozenset({"scan_forex", "get_currency_strength"}))
    news = bool(re.search(r"\b(why.*(?:move|moving|movement)|news|macro|headline|breaking|x posts?|twitter|event risk)\b", text))
    detected = detect_market(message)
    if detected:
        scan_tool = "scan_forex" if detected[0] == "forex" else "scan_crypto"
        if news:
            return FastPathRoute(
                "market_explanation",
                frozenset({"get_market_snapshot", scan_tool, "get_currency_strength", "get_volume_profile"}),
                True,
            )
        if re.search(r"\b(entry|trade plan|setup|levels?|sl|stop|targets?|tp1|tp2|risk)\b", text):
            return FastPathRoute(
                "entry",
                frozenset({"get_market_snapshot", scan_tool, "get_volume_profile"}),
            )
        return FastPathRoute("check", frozenset({"get_market_snapshot", scan_tool}))
    if needs_current_context(text):
        return FastPathRoute("news_fallback", frozenset(), True, False)
    return FastPathRoute("hermes_fallback", frozenset(), False, False)


class TimedToolExecutor:
    def __init__(self, tools: Any, *, timeout_seconds: float, cache_ttl_seconds: float) -> None:
        self.tools = tools
        self.timeout_seconds = timeout_seconds
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @staticmethod
    def _key(name: str, args: dict[str, Any]) -> str:
        return f"{name}:{json.dumps(args, sort_keys=True, default=str)}"

    async def call(self, name: str, args: dict[str, Any], *, request_id: str = "-") -> dict[str, Any]:
        key = self._key(name, args)
        now = monotonic()
        cached = self._cache.get(key)
        if cached and now - cached[0] <= self.cache_ttl_seconds:
            logger.info(
                "dependency_timing request_id=%s dependency=%s duration_ms=0.0 cache_hit=true status=ok",
                request_id,
                name,
            )
            return cached[1]
        started = monotonic()
        status = "ok"
        try:
            handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] = getattr(self.tools, name)
            value = await asyncio.wait_for(handler(args), timeout=self.timeout_seconds)
            result = value if isinstance(value, dict) else {}
            self._cache[key] = (monotonic(), result)
            return result
        except TimeoutError:
            status = "timeout"
            return {"error": f"{name} timed out", "timed_out": True}
        except Exception as exc:
            status = type(exc).__name__
            return {"error": str(exc), "error_type": type(exc).__name__}
        finally:
            logger.info(
                "dependency_timing request_id=%s dependency=%s duration_ms=%.1f cache_hit=false status=%s",
                request_id,
                name,
                (monotonic() - started) * 1000,
                status,
            )

    async def call_many(
        self,
        calls: list[tuple[str, dict[str, Any]]],
        *,
        request_id: str,
    ) -> dict[str, dict[str, Any]]:
        values = await asyncio.gather(
            *(self.call(name, args, request_id=request_id) for name, args in calls)
        )
        return {name: value for (name, _), value in zip(calls, values)}
