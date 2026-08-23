from __future__ import annotations

import asyncio
from collections import defaultdict
import json
import logging
from time import monotonic
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from app.trading_agent.config import TradingAgentSettings
from app.trading_agent.fast_path import FastPathRoute, TimedToolExecutor, route_request
from app.trading_agent.grok import GrokContextClient
from app.trading_agent.hermes import HermesOrchestrator
from app.trading_agent.market_context import assess_market_context, render_market_context
from app.trading_agent.response_context import SmartResponseContextBuilder, detect_market
from app.trading_agent.scope import unsupported_crypto_asset_from_message, unsupported_market_response
from app.trading_agent.session_store import ConversationStore
from app.trading_agent.tools import SwiftChartReadOnlyTools


logger = logging.getLogger("swiftchart.trading_agent.service")
timing_logger = logging.getLogger("swiftchart.trading_agent.timing")


def _item(value: Any) -> dict[str, Any]:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value if isinstance(value, dict) else {}


class TradingAgentService:
    def __init__(self, settings: TradingAgentSettings, *, orchestrator=None, grok=None, sessions=None,
                 response_context=None, tool_executor=None) -> None:
        self.settings = settings
        self.orchestrator = orchestrator or HermesOrchestrator(settings)
        self.tools = getattr(self.orchestrator, "tools", None) or SwiftChartReadOnlyTools()
        self.grok = grok or GrokContextClient(settings)
        self.sessions = sessions or ConversationStore(settings.state_path, max_messages=settings.max_history_messages)
        self.response_context = response_context or SmartResponseContextBuilder(self.tools)
        self.tool_executor = tool_executor or TimedToolExecutor(
            self.tools, timeout_seconds=settings.tool_timeout_seconds,
            cache_ttl_seconds=settings.cache_ttl_seconds,
        )
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    @staticmethod
    def session_key(*, chat_id: int, user_id: int) -> str:
        return f"telegram:{chat_id}:{user_id}"

    @staticmethod
    def _calls(route: FastPathRoute, detected: tuple[str, str] | None) -> list[tuple[str, dict[str, Any]]]:
        if route.intent == "active_trade_management" and detected is None:
            return [("get_active_trades", {"market_type": "all", "limit": 10})]
        if route.intent == "entry_request" and detected is None and "scan_forex" in route.tools:
            return [("scan_forex", {"limit": 10}), ("get_currency_strength", {"horizon": "24H"})]
        if detected is None and "get_currency_strength" in route.tools:
            return [("get_currency_strength", {"horizon": "24H"})]
        if detected is None:
            return []
        market_type, symbol = detected
        common = {"market_type": market_type, "symbol": symbol, "timeframe": "1H"}
        args = {
            "get_market_snapshot": common,
            "scan_forex": {"symbol": symbol, "limit": 10},
            "scan_crypto": common,
            "get_active_trades": {"market_type": market_type, "symbol": symbol, "limit": 10},
            "get_currency_strength": {"horizon": "24H"},
            "get_volume_profile": common,
        }
        return [(name, args[name]) for name in sorted(route.tools) if name in args]

    async def _timed_grok(self, text: str, *, request_id: str, enabled: bool):
        if not enabled:
            timing_logger.info(
                "dependency_timing request_id=%s dependency=grok duration_ms=0.0 cache_hit=false status=skipped",
                request_id,
            )
            return None
        started = monotonic()
        context = await self.grok.fetch(text)
        timing_logger.info(
            "dependency_timing request_id=%s dependency=grok duration_ms=%.1f cache_hit=false status=%s",
            request_id, (monotonic() - started) * 1000, "ok" if context else "fallback",
        )
        return context

    @staticmethod
    def _global_reply(route: FastPathRoute, payloads: dict[str, dict[str, Any]]) -> str | None:
        if route.intent == "active_trade_management":
            data = payloads.get("get_active_trades", {})
            trades = [_item(v) for v in [*data.get("forex", []), *data.get("crypto", [])]]
            lines = [f"ACTIVE TRADES — {len(trades)}"]
            for trade in trades[:5]:
                lines.append(
                    f"{trade.get('symbol') or trade.get('pair') or 'Unknown'}: "
                    f"{trade.get('direction', '')} | {trade.get('status') or trade.get('opportunity_status') or 'ACTIVE'}"
                )
            if not trades:
                lines.append("No active persisted trades.")
            lines.append("Read-only status; no trade was changed.")
            return "\n".join(lines)
        if route.intent == "entry_request" and "scan_forex" in route.tools and "get_market_snapshot" not in route.tools:
            signals = [_item(v) for v in payloads.get("scan_forex", {}).get("signals", [])]
            lines = ["BEST FOREX SETUPS"]
            for signal in signals[:3]:
                lines.append(
                    f"{signal.get('symbol', 'Unknown')}: {signal.get('direction', '')} | "
                    f"Score {signal.get('setup_score', 'unavailable')} | {signal.get('status', '')}"
                )
            if not signals:
                lines.append("NO ENTRY YET — no validated persisted setup is active.")
            lines.append("Scanner data is persisted/cached; no new scan was run.")
            return "\n".join(lines)
        return None

    @staticmethod
    def _market_from_history(history: list[dict[str, Any]]) -> tuple[str, str] | None:
        for item in reversed(history):
            if item.get("role") != "user":
                continue
            detected = detect_market(str(item.get("content") or ""))
            if detected:
                return detected
        return None

    @staticmethod
    def _informational_prompt(
        route: FastPathRoute,
        payloads: dict[str, dict[str, Any]],
        detected: tuple[str, str] | None,
    ) -> str:
        data = json.dumps(payloads, ensure_ascii=False, default=str)[:12000]
        scope = f"Market in context: {detected[1]}." if detected else "Scope: broad Forex/macro outlook."
        if route.intent == "general_market_outlook":
            task = (
                "Answer the general outlook directly. Cover USD, EUR, GBP, JPY, gold/risk sentiment, "
                "major upcoming events, and concise bull/base/bear scenarios when supported by the supplied data."
            )
        elif route.intent == "news_macro_question":
            task = "Answer the news/macro question directly and separate confirmed facts from inference."
        else:
            task = "Answer the informational market-analysis question directly."
        return (
            "[INFORMATIONAL INTENT — NOT EXECUTABLE TRADE VALIDATION]\n"
            f"Intent: {route.intent}. {scope}\n{task}\n"
            "A closed market does not block this answer. Label price/signal data as latest available or cached "
            "when freshness is uncertain. Do not tell the user only to wait for reopening. State briefly that "
            "exact entries and live signals still require market-open revalidation. Do not invent events or levels.\n"
            f"Read-only SwiftChart data: {data}\n"
            "[END INFORMATIONAL INTENT]"
        )

    @staticmethod
    def _closed_pair_reply(smart: Any) -> str:
        wanted = ("Header: ", "Market:", "Last:", "Bias:", "Current SwiftChart decision:", "Data warning:")
        lines = []
        for line in smart.prompt_block.splitlines():
            if line.startswith(wanted):
                lines.append(line.replace("Header: ", "", 1))
        lines.append("Latest available/cached analysis is shown; exact entries require market-open revalidation.")
        return "\n".join(lines)

    async def handle_message(self, *, chat_id: int, user_id: int, text: str) -> str:
        request_id, started = uuid4().hex[:12], monotonic()
        unsupported = unsupported_crypto_asset_from_message(text)
        if unsupported is not None:
            return unsupported_market_response(unsupported)
        session_key = self.session_key(chat_id=chat_id, user_id=user_id)
        async with self._locks[session_key]:
            history = self.sessions.get_history(session_key)[-self.settings.relevant_history_messages:]
            route = route_request(text, history)
            if route.acknowledgement:
                response = "You’re welcome." if "thank" in text.lower() else "Okay."
                self.sessions.replace_history(
                    session_key,
                    [*history, {"role": "user", "content": text}, {"role": "assistant", "content": response}],
                )
                return response
            if route.needs_clarification:
                response = (
                    "Which market or pair should I check for an entry?"
                    if route.intent == "entry_request"
                    else "Do you want a general market outlook, a specific pair analysis, or an entry check?"
                )
                self.sessions.replace_history(
                    session_key,
                    [*history, {"role": "user", "content": text}, {"role": "assistant", "content": response}],
                )
                return response
            detected = detect_market(text)
            if detected is None and route.intent == "general_followup":
                detected = self._market_from_history(history)
            market_key = f"{detected[0]}:{detected[1]}" if detected else None
            previous = self.sessions.get_market_context(session_key, market_key) if market_key else None
            calls = self._calls(route, detected)
            payloads, current_context = await asyncio.gather(
                self.tool_executor.call_many(calls, request_id=request_id),
                self._timed_grok(text, request_id=request_id, enabled=route.needs_news),
            )
            smart = None
            if detected and route.intent in {
                "pair_analysis", "entry_request", "news_macro_question", "active_trade_management",
            }:
                smart = await self.response_context.build(
                    text, previous=previous, tool_payloads=payloads if route.tools else None,
                )
                smart = self.response_context.with_news_context(
                    smart, previous=previous, current_context=current_context,
                )
            response, path = self._global_reply(route, payloads), "fast"
            if response is None and route.bypass_hermes and smart is not None:
                response = (
                    self._closed_pair_reply(smart)
                    if route.intent == "pair_analysis" and smart.state.get("market_open") is False
                    else smart.compact_reply
                )
                if current_context is not None:
                    assessment = assess_market_context(
                        technical_decision=smart.state.get("decision"),
                        technical_confidence=smart.state.get("technical_confidence"),
                        context=current_context,
                    )
                    response = render_market_context(response, assessment, current_context)
                elif route.needs_news:
                    response = (
                        f"{response}\n\nNews:\n"
                        "Current news lookup timed out; no unverified headline was added."
                    )
            if response is None:
                path = "hermes"
                smart_prompt = smart.prompt_block if smart else None
                if route.intent in {"general_market_outlook", "news_macro_question"}:
                    smart_prompt = self._informational_prompt(route, payloads, detected)
                if smart and current_context:
                    assessment = assess_market_context(
                        technical_decision=smart.state.get("decision"),
                        technical_confidence=smart.state.get("technical_confidence"),
                        context=current_context,
                    )
                    smart_prompt = (
                        f"{smart_prompt}\nMacro assessment: technical_decision={assessment.technical_decision}; "
                        f"technical_confidence={assessment.technical_confidence}; modifier={assessment.confidence_modifier:+g}; "
                        f"final_presentation={assessment.final_presentation}; {assessment.summary}"
                    )
                hermes_started, timed_out = monotonic(), False
                try:
                    result = await asyncio.wait_for(
                        self.orchestrator.respond(
                            message=text, history=history, session_key=session_key,
                            current_context=current_context, smart_context=smart_prompt,
                        ),
                        timeout=self.settings.hermes_timeout_seconds,
                    )
                    response = str(result["final_response"])
                except TimeoutError:
                    timed_out = True
                    response = "WAIT — analysis timed out. No entry was created; retry shortly."
                finally:
                    timing_logger.info(
                        "dependency_timing request_id=%s dependency=hermes duration_ms=%.1f cache_hit=false status=%s",
                        request_id, (monotonic() - hermes_started) * 1000, "timeout" if timed_out else "ok",
                    )
            if smart is not None:
                self.sessions.replace_market_context(
                    session_key, f"{smart.market_type}:{smart.symbol}", smart.state,
                )
            self.sessions.replace_history(
                session_key,
                [*history, {"role": "user", "content": text}, {"role": "assistant", "content": response}],
            )
            elapsed = (monotonic() - started) * 1000
            timing_logger.info(
                "request_timing request_id=%s route=%s path=%s total_ms=%.1f tool_count=%s grok=%s",
                request_id, route.intent, path, elapsed, len(calls), route.needs_news,
            )
            logger.info(
                "agent_turn_complete chat_id=%s user_id=%s route=%s path=%s latency_ms=%.1f",
                chat_id, user_id, route.intent, path, elapsed,
            )
            return response

    def reset(self, *, chat_id: int, user_id: int) -> None:
        self.sessions.reset(self.session_key(chat_id=chat_id, user_id=user_id))
