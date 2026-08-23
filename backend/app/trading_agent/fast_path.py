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
    requires_fresh_validation: bool = False
    acknowledgement: bool = False
    needs_clarification: bool = False
    long_form: bool = False


_ACKNOWLEDGEMENT = re.compile(
    r"^(?:ok(?:ay)?|thanks?(?: you)?|thank you|got it|understood|alright|sounds good)[.! ]*$",
    re.IGNORECASE,
)
_GENERAL_OUTLOOK = re.compile(
    r"\b(?:general\s+(?:market\s+)?outlook|market\s+outlook|weekly\s+(?:market\s+)?outlook|"
    r"outlook\s+(?:for\s+)?(?:this|the|next|new|coming)\s+week|"
    r"(?:this|the|next|new|coming)\s+week(?:'s)?\s+(?:market\s+)?outlook|"
    r"market\s+themes?|risk\s+sentiment)\b",
    re.IGNORECASE,
)
_GENERAL_CLARIFICATION = re.compile(
    r"\b(?:i\s+(?:am|'m)\s+(?:talking|asking)\s+about|i\s+mean|generally|in\s+general)\b.*"
    r"\b(?:general|market|weekly|macro|outlook|week)\b",
    re.IGNORECASE,
)
_NEWS_MACRO = re.compile(
    r"\b(?:why.*(?:move|moving|movement)|news|macro|headline|breaking|x posts?|twitter|"
    r"event risk|economic (?:event|calendar)|central[- ]banks?|interest rates?|cpi|nfp|fomc|ecb|boe|boj)\b",
    re.IGNORECASE,
)
_ACTIVE_MANAGEMENT = re.compile(
    r"\b(?:(?:active|open|current)\s+(?:trade|position)s?|manage\s+(?:my\s+)?(?:trade|position)|"
    r"move\s+(?:my\s+)?(?:stop|sl)|trail(?:ing)?\s+(?:stop|sl))\b",
    re.IGNORECASE,
)
_ENTRY_REQUEST = re.compile(
    r"\b(?:entry|trade plan|buy now|sell now|should i (?:buy|sell|enter)|live signal|"
    r"validat(?:e|ion)|revalidat(?:e|ion)|fresh scan|scan (?:the )?market|"
    r"setup|stop loss|\bsl\b|targets?|\btp[12]?\b|risk)\b",
    re.IGNORECASE,
)
_AMBIGUOUS = re.compile(
    r"^(?:what(?:'s| is) the outlook|what should i do|any ideas?|check (?:it|the market)|thoughts?)\??$",
    re.IGNORECASE,
)


def route_request(message: str, history: list[dict[str, Any]] | None = None) -> FastPathRoute:
    text = (message or "").strip().lower()
    history = history or []
    if _ACKNOWLEDGEMENT.fullmatch(text):
        return FastPathRoute("general_followup", frozenset(), acknowledgement=True)
    detected = detect_market(message)
    # Explicit clarification is evaluated before prior-turn context so the user's
    # latest correction always wins over an earlier inferred pair/entry intent.
    if _GENERAL_CLARIFICATION.search(text) or (_GENERAL_OUTLOOK.search(text) and detected is None):
        return FastPathRoute(
            "general_market_outlook", frozenset({"get_currency_strength"}), True, False,
            long_form=bool(FULL_ANALYSIS_PATTERN.search(text)),
        )
    news = bool(_NEWS_MACRO.search(text))
    if news:
        tools = {"get_currency_strength"}
        if detected:
            tools.update({
                "get_market_snapshot",
                "get_volume_profile",
                "scan_forex" if detected[0] == "forex" else "scan_crypto",
            })
        return FastPathRoute(
            "news_macro_question", frozenset(tools), True, bool(detected),
            long_form=bool(FULL_ANALYSIS_PATTERN.search(text)),
        )
    if _ACTIVE_MANAGEMENT.search(text):
        return FastPathRoute("active_trade_management", frozenset({"get_active_trades"}))
    if re.search(r"\b(best|top|find)\b.*\bforex\b.*\b(setup|signal|trade)", text):
        return FastPathRoute(
            "entry_request", frozenset({"scan_forex", "get_currency_strength"}),
            requires_fresh_validation=True,
        )
    if detected:
        scan_tool = "scan_forex" if detected[0] == "forex" else "scan_crypto"
        if _ENTRY_REQUEST.search(text):
            return FastPathRoute(
                "entry_request",
                frozenset({"get_market_snapshot", scan_tool, "get_volume_profile"}),
                requires_fresh_validation=True,
                long_form=bool(FULL_ANALYSIS_PATTERN.search(text)),
            )
        return FastPathRoute(
            "pair_analysis", frozenset({"get_market_snapshot", scan_tool}),
            bypass_hermes=not bool(FULL_ANALYSIS_PATTERN.search(text)),
            long_form=bool(FULL_ANALYSIS_PATTERN.search(text)),
        )
    if _ENTRY_REQUEST.search(text):
        return FastPathRoute(
            "entry_request", frozenset(), requires_fresh_validation=True,
            needs_clarification=True,
        )
    if _AMBIGUOUS.fullmatch(text) and not history:
        return FastPathRoute("general_followup", frozenset(), needs_clarification=True)
    if needs_current_context(text):
        return FastPathRoute("news_macro_question", frozenset(), True, False)
    return FastPathRoute("general_followup", frozenset(), False, False)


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
