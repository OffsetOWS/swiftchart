from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace
from time import monotonic

import httpx
import pytest
from telegram.constants import ParseMode
from telegram.ext import MessageHandler

from app.forex.config import SUPPORTED_FOREX_PAIRS
from app.trading_agent.config import TradingAgentSettings
from app.trading_agent.grok import GrokContextClient, needs_current_context
from app.trading_agent.grok import GrokContext
from app.trading_agent.fast_path import TimedToolExecutor, route_request
from app.trading_agent.hermes import HermesOrchestrator, SYSTEM_PROMPT
from app.trading_agent.market_context import assess_market_context, render_market_context
from app.trading_agent.response_context import SmartResponseContextBuilder
from app.trading_agent.scope import ALLOWED_CRYPTO_ASSETS, UnsupportedMarket
from app.trading_agent.scope import unsupported_crypto_asset_from_message
from app.trading_agent.service import TradingAgentService
from app.trading_agent.session_store import ConversationStore
from app.trading_agent.tools import SwiftChartReadOnlyTools, TOOLSET_NAME
from app.services.volume_profile import calculate_volume_profile
from trading_agent_bot.handlers import SERVICE_KEY, SETTINGS_KEY, handle_text, telegram_html
from trading_agent_bot.main import build_application as build_trading_agent_application


TOOL_NAMES = {
    "scan_forex",
    "scan_crypto",
    "get_signal",
    "get_market_snapshot",
    "get_currency_strength",
    "get_volume_profile",
    "get_active_trades",
    "get_trade_history",
    "calculate_risk",
}


@pytest.fixture(autouse=True)
def paid_bot_test_chat(monkeypatch):
    from app.services import telegram_access
    async def paid_access(chat_id, feature, **kwargs):
        return chat_id == 99
    monkeypatch.setattr(telegram_access, 'has_access', paid_access)


def settings(tmp_path: Path, **overrides) -> TradingAgentSettings:
    values = {
        "telegram_bot_token": "123456:TRADING_AGENT_TEST_TOKEN",
        "allowed_user_ids": frozenset({42}),
        "allowed_chat_ids": frozenset(),
        "state_path": tmp_path / "agent-state.db",
        "log_path": tmp_path / "agent.log",
        "aws_region": "us-east-1",
        "bedrock_model_id": "us.anthropic.claude-sonnet-4-6",
        "bedrock_endpoint_url": "https://bedrock-runtime.us-east-1.amazonaws.com",
        "hermes_agent_path": None,
        "xai_api_key": "xai-test-key",
        "xai_api_base_url": "https://api.x.ai/v1",
        "grok_model": "grok-4.6",
        "grok_timeout_seconds": 0.1,
        "max_history_messages": 40,
        "max_tool_iterations": 8,
        "max_response_tokens": 512,
    }
    values.update(overrides)
    return TradingAgentSettings(**values)


class FakeService:
    def __init__(self, response: str = "Read-only response") -> None:
        self.response = response
        self.messages: list[dict] = []
        self.resets: list[dict] = []

    async def handle_message(self, **kwargs) -> str:
        self.messages.append(kwargs)
        return self.response

    def reset(self, **kwargs) -> None:
        self.resets.append(kwargs)


class NoSmartContext:
    async def build(self, *args, **kwargs):
        return None

    def with_news_context(self, context, **kwargs):
        return context


class EmptyToolExecutor:
    async def call_many(self, calls, *, request_id):
        return {}


class FakeMessage:
    def __init__(self, text: str) -> None:
        self.text = text
        self.replies: list[str] = []
        self.reply_kwargs: list[dict] = []

    async def reply_text(self, text: str, **kwargs) -> None:
        self.replies.append(text)
        self.reply_kwargs.append(kwargs)


class FakeBot:
    def __init__(self) -> None:
        self.actions: list[dict] = []

    async def send_chat_action(self, **kwargs) -> None:
        self.actions.append(kwargs)


def fake_update(text: str, *, user_id: int = 42, chat_id: int = 99):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(id=chat_id,type="private"),
        effective_message=FakeMessage(text),
    )


def fake_context(config: TradingAgentSettings, service: FakeService):
    bot = FakeBot()
    return SimpleNamespace(
        application=SimpleNamespace(bot_data={SETTINGS_KEY: config, SERVICE_KEY: service}),
        bot=bot,
    )


def test_separate_bot_routes_normal_text_to_agent_handler(tmp_path):
    app = build_trading_agent_application(settings=settings(tmp_path), service=FakeService())
    handlers = [handler for group in app.handlers.values() for handler in group]

    assert any(isinstance(handler, MessageHandler) and handler.callback is handle_text for handler in handlers)
    assert app.bot.token == "123456:TRADING_AGENT_TEST_TOKEN"


def test_natural_language_message_is_accepted(tmp_path):
    service = FakeService("BTC snapshot is available.")
    context = fake_context(settings(tmp_path), service)
    update = fake_update("What is happening with BTC right now?")

    asyncio.run(handle_text(update, context))

    assert service.messages == [{"chat_id": 99, "user_id": 42, "text": "What is happening with BTC right now?"}]
    assert update.effective_message.replies == ["BTC snapshot is available."]
    assert update.effective_message.reply_kwargs == [
        {"parse_mode": ParseMode.HTML, "disable_web_page_preview": True}
    ]
    assert len(context.bot.actions) == 1


def test_telegram_reply_converts_markdown_bold_to_safe_html(tmp_path):
    service = FakeService("**EURUSD — NO TRADE**\n## Plan\nUse <validated> levels only.")
    context = fake_context(settings(tmp_path), service)
    update = fake_update("Analyze EURUSD")

    asyncio.run(handle_text(update, context))

    reply = update.effective_message.replies[0]
    assert reply.startswith("<b>EURUSD — NO TRADE</b>\n<b>Plan</b>")
    assert "**" not in reply
    assert "&lt;validated&gt;" in reply
    assert update.effective_message.reply_kwargs[0]["parse_mode"] == ParseMode.HTML


def test_unauthorized_user_is_denied_before_agent_call(tmp_path):
    service = FakeService()
    context = fake_context(settings(tmp_path), service)
    update = fake_update("Show me EURUSD", user_id=777, chat_id=777)

    asyncio.run(handle_text(update, context))

    assert service.messages == []
    assert len(update.effective_message.replies) == 1
    assert "Agent Swift requires an active Pro plan" in update.effective_message.replies[0]


def test_authorization_denies_by_default(tmp_path):
    config = settings(tmp_path, allowed_user_ids=frozenset(), allowed_chat_ids=frozenset())

    assert not config.is_authorized(user_id=1, chat_id=2)
    try:
        config.validate_for_bot()
    except RuntimeError as exc:
        assert "denies access by default" in str(exc)
    else:
        raise AssertionError("Missing authorization allowlist must fail startup validation")


class FakeRegistry:
    def __init__(self) -> None:
        self.entries: list[dict] = []

    def register(self, **kwargs) -> None:
        self.entries.append(kwargs)


def test_hermes_registers_only_requested_read_only_tools(tmp_path):
    registry = FakeRegistry()
    orchestrator = HermesOrchestrator(
        settings(tmp_path),
        agent_factory=lambda **kwargs: None,
        registry=registry,
    )

    registered = set(orchestrator.register_tools())

    assert registered == TOOL_NAMES
    assert {entry["name"] for entry in registry.entries} == TOOL_NAMES
    assert {entry["toolset"] for entry in registry.entries} == {TOOLSET_NAME}
    assert all(entry["is_async"] for entry in registry.entries)


def test_bedrock_is_primary_hermes_provider_and_openrouter_is_absent(monkeypatch, tmp_path):
    captured: dict = {}
    monkeypatch.delenv("AWS_REGION", raising=False)

    class FakeAgent:
        def run_conversation(self, message, **kwargs):
            captured["message"] = message
            captured["conversation"] = kwargs
            return {
                "final_response": "Bedrock response",
                "messages": [{"role": "assistant", "content": "Bedrock response"}],
            }

    def factory(**kwargs):
        captured["agent"] = kwargs
        return FakeAgent()

    orchestrator = HermesOrchestrator(
        settings(tmp_path),
        agent_factory=factory,
        registry=FakeRegistry(),
    )
    result = asyncio.run(
        orchestrator.respond(
            message="Show active trades",
            history=[],
            session_key="telegram:99:42",
        )
    )

    assert result["final_response"] == "Bedrock response"
    assert captured["agent"]["provider"] == "bedrock"
    assert captured["agent"]["api_mode"] == "bedrock_converse"
    assert captured["agent"]["model"] == "us.anthropic.claude-sonnet-4-6"
    assert captured["agent"]["enabled_toolsets"] == [TOOLSET_NAME]
    assert captured["agent"]["base_url"] == "https://bedrock-runtime.us-east-1.amazonaws.com"
    assert captured["agent"]["max_tokens"] == 512
    assert "openrouter" not in repr(captured).lower()
    assert __import__("os").environ["AWS_REGION"] == "us-east-1"


def test_simple_follow_up_gets_direct_two_sentence_instruction(tmp_path):
    captured: dict = {}

    class FakeAgent:
        def run_conversation(self, message, **kwargs):
            captured["message"] = message
            return {"final_response": "Wait for confirmation.", "messages": []}

    orchestrator = HermesOrchestrator(
        settings(tmp_path),
        agent_factory=lambda **kwargs: FakeAgent(),
        registry=FakeRegistry(),
    )
    asyncio.run(
        orchestrator.respond(
            message="Why wait?",
            history=[{"role": "assistant", "content": "Previous EURUSD analysis"}],
            session_key="telegram:99:42",
        )
    )

    assert "DIRECT FOLLOW-UP" in captured["message"]
    assert "no more than two short sentences" in captured["message"]
    assert "Do not repeat the prior analysis" in captured["message"]


class TimeoutClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, *args, **kwargs):
        request = httpx.Request("POST", "https://api.x.ai/v1/responses")
        raise httpx.ReadTimeout("timed out", request=request)


class FailureClient(TimeoutClient):
    async def post(self, *args, **kwargs):
        request = httpx.Request("POST", "https://api.x.ai/v1/responses")
        response = httpx.Response(503, request=request)
        raise httpx.HTTPStatusError("unavailable", request=request, response=response)


class SuccessClient(TimeoutClient):
    def __init__(self, capture: dict) -> None:
        self.capture = capture

    async def post(self, url, **kwargs):
        self.capture["url"] = url
        self.capture["payload"] = kwargs["json"]
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "output_text": "Confirmed market context.",
                "output": [{"type": "x_search_call", "results": [{"url": "https://x.com/example/status/1"}]}],
            },
        )


class EscapedMetadataClient(TimeoutClient):
    async def post(self, url, **kwargs):
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            request=request,
            json={
                "output_text": (
                    r'CONTEXT\_META {"event\_risk":"MEDIUM","alignment":"NEUTRAL",'
                    r'"event\_minutes":null,"abnormal\_volatility":false}'
                    "\nUSD positioning is mixed ahead of this week's data."
                ),
            },
        )


def test_grok_timeout_degrades_without_raising(tmp_path):
    client = GrokContextClient(settings(tmp_path), client_factory=lambda **kwargs: TimeoutClient())

    result = asyncio.run(client.fetch("What is the latest breaking BTC news?"))

    assert result is None


def test_grok_failure_degrades_without_raising(tmp_path):
    client = GrokContextClient(settings(tmp_path), client_factory=lambda **kwargs: FailureClient())

    result = asyncio.run(client.fetch("What are people on X saying about ETH today?"))

    assert result is None


def test_grok_current_context_uses_x_and_web_search(tmp_path):
    capture: dict = {}
    client = GrokContextClient(
        settings(tmp_path),
        client_factory=lambda **kwargs: SuccessClient(capture),
    )

    result = asyncio.run(client.fetch("What is the latest BTC news on X?"))

    assert result.text == "Confirmed market context."
    assert result.sources == ("https://x.com/example/status/1",)
    assert capture["url"] == "https://api.x.ai/v1/responses"
    assert capture["payload"]["tools"] == [{"type": "x_search"}, {"type": "web_search"}]
    assert capture["payload"]["max_turns"] == 1
    assert "must not override or modify SwiftChart" in capture["payload"]["instructions"]


def test_grok_strips_escaped_metadata_without_colon_from_visible_news(tmp_path):
    client = GrokContextClient(
        settings(tmp_path),
        client_factory=lambda **kwargs: EscapedMetadataClient(),
    )

    result = asyncio.run(client.fetch("What is the latest EURUSD news?"))

    assert result.event_risk == "MEDIUM"
    assert result.alignment == "NEUTRAL"
    assert result.event_minutes is None
    assert result.abnormal_volatility is False
    assert result.text == "USD positioning is mixed ahead of this week's data."
    assert "CONTEXT_META" not in result.text


def test_news_renderer_never_displays_context_metadata_line():
    context = GrokContext(
        r'CONTEXT\_META {"event\_risk":"MEDIUM"}'
        "\nUSD positioning is mixed ahead of this week's data."
    )
    assessment = assess_market_context(
        technical_decision="NO_TRADE", technical_confidence=70, context=context,
    )

    reply = render_market_context("EURUSD — WAIT", assessment, context)

    assert "CONTEXT" not in reply
    assert "USD positioning is mixed" in reply


def test_news_renderer_removes_markdown_and_internal_citation_markers():
    context = GrokContext(
        "Gold rose after the release [Reuters](https://example.com/story) 【1†source】 [2]."
    )
    assessment = assess_market_context(
        technical_decision="NO_TRADE", technical_confidence=70, context=context,
    )

    reply = render_market_context("XAUUSD — WAIT", assessment, context)

    assert "Gold rose after the release Reuters." in reply
    assert "https://" not in reply
    assert "【" not in reply
    assert "[2]" not in reply


def test_grok_retries_one_transient_failure_then_returns_context(tmp_path):
    capture: dict = {}
    attempts = 0

    def factory(**kwargs):
        nonlocal attempts
        attempts += 1
        return TimeoutClient() if attempts == 1 else SuccessClient(capture)

    client = GrokContextClient(settings(tmp_path), client_factory=factory)

    result = asyncio.run(client.fetch("What is the latest BTC news?"))

    assert attempts == 2
    assert result.text == "Confirmed market context."


def test_agent_prompt_makes_news_informational_without_changing_swiftchart_rules():
    assert "Forex is the primary market" in SYSTEM_PROMPT
    assert "BTC, ETH, and HYPE" in SYSTEM_PROMPT
    assert "never override, modify" in SYSTEM_PROMPT
    assert "Markdown tables" in SYSTEM_PROMPT
    assert "roughly 700 characters" in SYSTEM_PROMPT
    assert "simple follow-up" in SYSTEM_PROMPT


class SmartContextTools:
    def __init__(self, *, snapshot, signals):
        self.snapshot = snapshot
        self.signals = signals
        self.strength = {"horizon": "24H", "strength": {"EUR": 55, "USD": 40}}
        self.volume = {
            "poc": 1.1,
            "value_area_high": 1.105,
            "value_area_low": 1.095,
            "delta_percentage": 3.0,
        }

    async def get_market_snapshot(self, args):
        return {"market_type": "forex", "snapshot": self.snapshot}

    async def scan_forex(self, args):
        return {"market_type": "forex", "signals": self.signals}

    async def get_active_trades(self, args):
        return {"market_type": "forex", "forex": self.signals}

    async def get_currency_strength(self, args):
        return self.strength

    async def get_volume_profile(self, args):
        return self.volume


def smart_snapshot(**overrides):
    value = {
        "symbol": "EURUSD",
        "decision": "LONG",
        "current_price": 1.105,
        "bias": "BULLISH",
        "bias_reason": "Bullish BOS confirmed",
        "htf_context": "BULLISH",
        "regime": "BULLISH_TREND",
        "levels": {
            "confirmation": 1.103,
            "retest": 1.101,
            "invalidation": 1.097,
            "target_1": 1.11,
            "target_2": 1.115,
        },
        "buy_zones": [],
        "sell_zones": [],
    }
    value.update(overrides)
    return value


def xau_snapshot(*, price=4573.555, **overrides):
    value = {
        "symbol": "XAUUSD",
        "decision": "NO_TRADE",
        "current_price": price,
        "bias": "BEARISH",
        "bias_reason": "Bearish structure remains active",
        "htf_context": "NEUTRAL",
        "regime": "BEARISH_PULLBACK",
        "levels": {
            "confirmation": 4668.0,
            "retest": 4680.0,
            "invalidation": 4692.0,
            "target_1": 4550.0,
            "target_2": 4520.0,
        },
        "buy_zones": [],
        "sell_zones": [{
            "side": "SUPPLY", "low": 4677.75, "high": 4687.13,
            "state": "CONFIRMED", "strength": 92,
        }],
    }
    value.update(overrides)
    return value


def validated_long_signal():
    return {
        "id": "fx-1",
        "direction": "LONG",
        "status": "PENDING_ENTRY",
        "entry_type": "ZONE",
        "entry_low": 1.1,
        "entry_high": 1.101,
        "stop_loss": 1.097,
        "take_profit_1": 1.11,
        "take_profit_2": 1.115,
        "setup_score": 82,
        "market_regime": "BULLISH_TREND",
    }


def test_smart_context_outputs_valid_trade_plan_and_invalidation():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=smart_snapshot(), signals=[validated_long_signal()]),
        forex_open=lambda: True,
    )

    result = asyncio.run(builder.build("Give me a EURUSD trade plan"))

    assert "Response mode: CONCISE" in result.prompt_block
    assert "Header: EURUSD — BUY" in result.prompt_block
    assert "Last: 1.105" in result.prompt_block
    assert "Bias: Bullish | HTF: Bullish" in result.prompt_block
    assert "Priority: BUY" in result.prompt_block
    assert "Response classification: TRADE" in result.prompt_block
    assert "BUY LIMIT" in result.prompt_block
    assert "Entry zone: 1.1 - 1.101" in result.prompt_block
    assert "SL: 1.097" in result.prompt_block
    assert "TP1: 1.11" in result.prompt_block
    assert "TP2: 1.115" in result.prompt_block
    assert "Invalidation: price reaches the validated SL at 1.097" in result.prompt_block
    assert "mobile order: Header, Market/Last/Bias, Plan" in result.prompt_block


def test_full_analysis_is_long_form_opt_in_only():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=smart_snapshot(), signals=[validated_long_signal()]),
        forex_open=lambda: True,
    )

    compact = asyncio.run(builder.build("Analyze EURUSD"))
    detailed = asyncio.run(builder.build("Give me a full analysis of EURUSD"))
    show_everything = asyncio.run(builder.build("Show everything for EURUSD"))

    assert "Response mode: CONCISE" in compact.prompt_block
    assert "Response mode: FULL ANALYSIS" in detailed.prompt_block
    assert "Response mode: FULL ANALYSIS" in show_everything.prompt_block
    assert "In FULL ANALYSIS mode, details may be longer" in detailed.prompt_block


def test_default_pair_reply_is_compact_and_contains_only_core_trade_fields():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=smart_snapshot(), signals=[validated_long_signal()]),
        forex_open=lambda: True,
    )

    result = asyncio.run(builder.build("Analyze EURUSD"))
    reply = result.compact_reply

    assert reply.startswith("EURUSD — BUY\n\nMarket open | Last: 1.105")
    assert "Bias: Bullish | HTF: Bullish" in reply
    assert "Entry (BUY LIMIT): 1.1–1.101" in reply
    assert "SL: 1.097" in reply
    assert "TP1: 1.11" in reply
    assert "TP2: 1.115" in reply
    assert "\nWhy:\n" in reply
    assert len(reply.splitlines()) <= 16
    for omitted in ("Plan:", "Confidence/context:", "Priority:", "Response rules:", "Technical confidence"):
        assert omitted not in reply


def test_detailed_pair_analysis_keeps_extended_context_as_explicit_opt_in():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=smart_snapshot(), signals=[validated_long_signal()]),
        forex_open=lambda: True,
    )

    result = asyncio.run(builder.build("Show everything for EURUSD"))

    assert "Response mode: FULL ANALYSIS" in result.prompt_block
    assert "Confidence/context: 82; BULLISH" in result.prompt_block
    assert "Response rules:" in result.prompt_block


@pytest.mark.parametrize(
    "message,intent,tools,news",
    [
        ("Check EURUSD", "pair_analysis", {"get_market_snapshot", "scan_forex"}, False),
        ("Give me gold entry", "entry_request", {"get_market_snapshot", "scan_forex", "get_volume_profile"}, False),
        ("Why is gold moving?", "news_macro_question", {"get_market_snapshot", "scan_forex", "get_currency_strength", "get_volume_profile"}, True),
        ("Find best Forex setup", "entry_request", {"scan_forex", "get_currency_strength"}, False),
        ("Active trades", "active_trade_management", {"get_active_trades"}, False),
        ("What's the general market outlook this week?", "general_market_outlook", {"get_currency_strength"}, True),
        ("What's the market outlook for XAUUSD?", "pair_analysis", {"get_market_snapshot", "scan_forex"}, False),
    ],
)
def test_fast_path_routing(message, intent, tools, news):
    route = route_request(message)
    assert route.intent == intent
    assert route.tools == frozenset(tools)
    assert route.needs_news is news


class DelayedTools:
    def __init__(self, delay=0.05):
        self.delay = delay
        self.calls = 0

    async def first(self, args):
        self.calls += 1
        await asyncio.sleep(self.delay)
        return {"name": "first"}

    async def second(self, args):
        self.calls += 1
        await asyncio.sleep(self.delay)
        return {"name": "second"}


def test_independent_tools_execute_in_parallel():
    tools = DelayedTools()
    executor = TimedToolExecutor(tools, timeout_seconds=1, cache_ttl_seconds=1)
    started = monotonic()
    result = asyncio.run(executor.call_many([("first", {}), ("second", {})], request_id="parallel"))
    elapsed = monotonic() - started

    assert set(result) == {"first", "second"}
    assert elapsed < 0.09


def test_tool_timeout_returns_graceful_fallback():
    executor = TimedToolExecutor(DelayedTools(delay=0.05), timeout_seconds=0.01, cache_ttl_seconds=1)
    result = asyncio.run(executor.call("first", {}, request_id="timeout"))
    assert result["timed_out"] is True
    assert "timed out" in result["error"]


def test_fresh_tool_result_is_reused_from_cache():
    tools = DelayedTools(delay=0)
    executor = TimedToolExecutor(tools, timeout_seconds=1, cache_ttl_seconds=30)
    first = asyncio.run(executor.call("first", {"symbol": "EURUSD"}, request_id="one"))
    second = asyncio.run(executor.call("first", {"symbol": "EURUSD"}, request_id="two"))
    assert first == second
    assert tools.calls == 1


class PayloadExecutor:
    def __init__(self):
        self.calls = []

    async def call_many(self, calls, *, request_id):
        self.calls.extend(calls)
        return {
            "get_market_snapshot": {"snapshot": smart_snapshot()},
            "scan_forex": {"mode": "persisted_read_only", "signals": [validated_long_signal()]},
        }


def test_non_news_fast_path_skips_grok_and_hermes_and_logs_latency(caplog, tmp_path):
    class RecordingGrok:
        def __init__(self):
            self.calls = []

        async def fetch(self, text):
            self.calls.append(text)
            return None

    class NoHermes:
        def __init__(self):
            self.calls = []

        async def respond(self, **kwargs):
            self.calls.append(kwargs)
            return {"final_response": "unexpected", "messages": []}

    grok, hermes, executor = RecordingGrok(), NoHermes(), PayloadExecutor()
    builder = SmartResponseContextBuilder(SmartContextTools(snapshot=smart_snapshot(), signals=[]), forex_open=lambda: True)
    service = TradingAgentService(
        settings(tmp_path), grok=grok, orchestrator=hermes,
        sessions=ConversationStore(tmp_path / "fast.db"), response_context=builder,
        tool_executor=executor,
    )
    with caplog.at_level("INFO", logger="swiftchart.trading_agent.timing"):
        response = asyncio.run(service.handle_message(chat_id=99, user_id=42, text="Check EURUSD"))

    assert grok.calls == []
    assert hermes.calls == []
    assert {name for name, _ in executor.calls} == {"get_market_snapshot", "scan_forex"}
    assert response.startswith("EURUSD — BUY")
    assert any("request_timing" in record.message and "path=fast" in record.message for record in caplog.records)


def test_pair_specific_news_uses_compact_formatter_without_raw_stability_fields(tmp_path):
    class NoHermes:
        def __init__(self):
            self.calls = []

        async def respond(self, **kwargs):
            self.calls.append(kwargs)
            return {"final_response": "unexpected raw analysis", "messages": []}

    class PairNewsExecutor:
        async def call_many(self, calls, *, request_id):
            return {
                "get_market_snapshot": {"snapshot": smart_snapshot(
                    symbol="XAUUSD",
                    current_price=4602.99,
                    stability={"zones_created": 92, "zone_signature_changes": 34},
                )},
                "scan_forex": {"mode": "persisted_read_only", "signals": []},
                "get_currency_strength": {"horizon": "24H", "strength": {"USD": 25}},
                "get_volume_profile": {},
            }

    hermes = NoHermes()
    service = TradingAgentService(
        settings(tmp_path), orchestrator=hermes, grok=CurrentContextGrok(),
        sessions=ConversationStore(tmp_path / "pair-news-compact.db"),
        response_context=SmartResponseContextBuilder(
            SmartContextTools(snapshot=smart_snapshot(), signals=[]), forex_open=lambda: True,
        ),
        tool_executor=PairNewsExecutor(),
    )

    response = asyncio.run(service.handle_message(
        chat_id=99, user_id=42, text="Give me the XAUUSD outlook and latest news",
    ))

    assert response.startswith("XAUUSD — WAIT\n\nMarket open | Last: 4602.99")
    assert "\nNews:\nUpcoming macro events and current themes." in response
    assert "Stability" not in response
    assert "zones_created" not in response
    assert "Bias Confidence" not in response
    assert hermes.calls == []


def test_pair_specific_failed_news_lookup_is_omitted_without_debug_wording(tmp_path):
    class NoContext:
        async def fetch(self, text):
            return None

    class NoHermes:
        async def respond(self, **kwargs):
            raise AssertionError("pair news fallback must remain on the compact path")

    service = TradingAgentService(
        settings(tmp_path), orchestrator=NoHermes(), grok=NoContext(),
        sessions=ConversationStore(tmp_path / "pair-news-timeout.db"),
        response_context=SmartResponseContextBuilder(
            SmartContextTools(snapshot=smart_snapshot(), signals=[]), forex_open=lambda: True,
        ),
        tool_executor=PayloadExecutor(),
    )

    response = asyncio.run(service.handle_message(
        chat_id=99, user_id=42, text="Give me EURUSD outlook and latest news",
    ))

    assert "\nNews:" not in response
    assert "timed out" not in response.lower()
    assert "error" not in response.lower()
    assert "unexpected raw analysis" not in response


class InformationalOrchestrator:
    def __init__(self, response="General outlook answered"):
        self.calls = []
        self.response = response

    async def respond(self, **kwargs):
        self.calls.append(kwargs)
        return {"final_response": self.response, "messages": []}


class CurrentContextGrok:
    def __init__(self):
        self.calls = []

    async def fetch(self, text):
        self.calls.append(text)
        return GrokContext("Upcoming macro events and current themes.")


class StrengthExecutor:
    def __init__(self):
        self.calls = []

    async def call_many(self, calls, *, request_id):
        self.calls.extend(calls)
        return {"get_currency_strength": {"horizon": "24H", "strength": {"USD": 60, "EUR": 45}}}


def test_general_weekly_outlook_is_answered_during_weekend(tmp_path):
    orchestrator, grok, executor = InformationalOrchestrator(), CurrentContextGrok(), StrengthExecutor()
    service = TradingAgentService(
        settings(tmp_path), orchestrator=orchestrator, grok=grok,
        sessions=ConversationStore(tmp_path / "weekend-outlook.db"),
        response_context=SmartResponseContextBuilder(
            SmartContextTools(snapshot=smart_snapshot(), signals=[]), forex_open=lambda: False,
        ),
        tool_executor=executor,
    )

    response = asyncio.run(service.handle_message(
        chat_id=99, user_id=42, text="What's the general market outlook this new week?",
    ))

    assert response == "General outlook answered"
    assert grok.calls == ["What's the general market outlook this new week?"]
    prompt = orchestrator.calls[0]["smart_context"]
    assert "Intent: general_market_outlook" in prompt
    assert "A closed market does not block this answer" in prompt
    assert "exact entries and live signals still require market-open revalidation" in prompt
    assert "USD, EUR, GBP, JPY, gold/risk sentiment" in prompt


def test_latest_general_clarification_overrides_previous_entry_intent(tmp_path):
    store = ConversationStore(tmp_path / "clarification.db")
    key = TradingAgentService.session_key(chat_id=99, user_id=42)
    store.replace_history(key, [
        {"role": "user", "content": "Give me a EURUSD entry"},
        {"role": "assistant", "content": "Market closed; revalidate after reopening."},
    ])
    orchestrator = InformationalOrchestrator("Broad outlook, not an entry reply")
    service = TradingAgentService(
        settings(tmp_path), orchestrator=orchestrator, grok=CurrentContextGrok(), sessions=store,
        response_context=SmartResponseContextBuilder(
            SmartContextTools(snapshot=smart_snapshot(), signals=[]), forex_open=lambda: False,
        ),
        tool_executor=StrengthExecutor(),
    )

    response = asyncio.run(service.handle_message(
        chat_id=99, user_id=42, text="I am talking about general market outlook",
    ))

    assert response == "Broad outlook, not an entry reply"
    assert "Intent: general_market_outlook" in orchestrator.calls[0]["smart_context"]
    assert "NO ENTRY YET" not in orchestrator.calls[0]["smart_context"]


def test_macro_news_question_is_not_blocked_when_market_is_closed(tmp_path):
    orchestrator = InformationalOrchestrator("Macro answer")
    service = TradingAgentService(
        settings(tmp_path), orchestrator=orchestrator, grok=CurrentContextGrok(),
        sessions=ConversationStore(tmp_path / "macro-closed.db"),
        response_context=SmartResponseContextBuilder(
            SmartContextTools(snapshot=smart_snapshot(), signals=[]), forex_open=lambda: False,
        ),
        tool_executor=StrengthExecutor(),
    )

    response = asyncio.run(service.handle_message(
        chat_id=99, user_id=42, text="What are the main central-bank expectations this week?",
    ))

    assert response == "Macro answer"
    assert "Intent: news_macro_question" in orchestrator.calls[0]["smart_context"]
    assert "NO ENTRY YET" not in orchestrator.calls[0]["smart_context"]


def test_live_entry_request_remains_blocked_when_market_is_closed(tmp_path):
    service = TradingAgentService(
        settings(tmp_path), orchestrator=InformationalOrchestrator(), grok=CurrentContextGrok(),
        sessions=ConversationStore(tmp_path / "entry-closed.db"),
        response_context=SmartResponseContextBuilder(
            SmartContextTools(snapshot=smart_snapshot(), signals=[validated_long_signal()]),
            forex_open=lambda: False,
        ),
        tool_executor=PayloadExecutor(),
    )

    response = asyncio.run(service.handle_message(
        chat_id=99, user_id=42, text="Give me a live EURUSD entry",
    ))

    assert "Market closed | Last: 1.105" in response
    assert "NO ENTRY YET" in response
    assert "reopen" in response


def test_acknowledgement_does_not_repeat_analysis_or_call_dependencies(tmp_path):
    orchestrator, grok, executor = InformationalOrchestrator(), CurrentContextGrok(), StrengthExecutor()
    service = TradingAgentService(
        settings(tmp_path), orchestrator=orchestrator, grok=grok,
        sessions=ConversationStore(tmp_path / "ack.db"), tool_executor=executor,
    )

    response = asyncio.run(service.handle_message(chat_id=99, user_id=42, text="okay"))

    assert response == "Okay."
    assert orchestrator.calls == []
    assert grok.calls == []
    assert executor.calls == []


def test_ambiguous_request_asks_one_concise_clarification(tmp_path):
    orchestrator, grok, executor = InformationalOrchestrator(), CurrentContextGrok(), StrengthExecutor()
    service = TradingAgentService(
        settings(tmp_path), orchestrator=orchestrator, grok=grok,
        sessions=ConversationStore(tmp_path / "ambiguous.db"), tool_executor=executor,
    )

    response = asyncio.run(service.handle_message(chat_id=99, user_id=42, text="What should I do?"))

    assert response == "Do you want a general market outlook, a specific pair analysis, or an entry check?"
    assert response.count("?") == 1
    assert orchestrator.calls == []
    assert grok.calls == []
    assert executor.calls == []


def test_supportive_and_conflicting_news_have_bounded_modifiers():
    supportive = assess_market_context(
        technical_decision="BUY", technical_confidence=78,
        context=GrokContext("USD weakness supports setup", alignment="SUPPORTIVE"),
    )
    conflicting = assess_market_context(
        technical_decision="BUY", technical_confidence=78,
        context=GrokContext("USD strength conflicts", alignment="CONFLICTING"),
    )
    assert supportive.confidence_modifier == 3
    assert supportive.presentation_confidence == 81
    assert conflicting.confidence_modifier == -5
    assert conflicting.presentation_confidence == 73
    assert supportive.technical_confidence == conflicting.technical_confidence == 78


def test_high_impact_event_temporarily_gates_entry_to_wait():
    result = assess_market_context(
        technical_decision="BUY", technical_confidence=78,
        context=GrokContext("CPI due soon", event_risk="HIGH", event_minutes=20),
    )
    assert result.technical_decision == "BUY"
    assert result.final_presentation == "WAIT"
    assert result.entry_blocked is True
    assert "post-event revalidation" in result.summary


@pytest.mark.parametrize("technical", ["NO_TRADE", "BUY", "SELL"])
def test_news_cannot_create_or_reverse_swiftchart_trade(technical):
    context = GrokContext("Strong opposing narrative", alignment="CONFLICTING")
    result = assess_market_context(
        technical_decision=technical, technical_confidence=70, context=context,
    )
    expected = technical.replace("_", " ")
    assert result.technical_decision == expected
    assert result.final_presentation == expected
    if technical == "NO_TRADE":
        assert result.final_presentation == "NO TRADE"


def test_smart_context_says_no_entry_yet_for_invalid_setup():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=smart_snapshot(decision="NO_TRADE"), signals=[]),
        forex_open=lambda: True,
    )

    result = asyncio.run(builder.build("Analyze EURUSD"))

    assert "Priority: WAIT" in result.prompt_block
    assert "Response classification: WAIT" in result.prompt_block
    assert "NO ENTRY YET" in result.prompt_block
    assert "No clean entry condition is available" in result.prompt_block


def test_watch_opportunity_uses_existing_zone_without_validated_signal():
    builder = SmartResponseContextBuilder(
        SmartContextTools(
            snapshot=smart_snapshot(
                decision="NO_TRADE",
                current_price=1.106,
                buy_zones=[{
                    "side": "DEMAND", "low": 1.1, "high": 1.101,
                    "state": "CONFIRMED", "strength": 86,
                }],
            ),
            signals=[],
        ),
        forex_open=lambda: True,
    )

    result = asyncio.run(builder.build("Analyze EURUSD"))
    reply = result.compact_reply

    assert "Response classification: WATCH" in result.prompt_block
    assert reply.startswith("EURUSD — BULLISH WATCH")
    assert "Buy zone: 1.1–1.101" in reply
    assert "Buy condition:\nPrice must pull back into demand, hold it, and reclaim 1.103" in reply
    assert "Invalidation: 1.097" in reply
    assert "TP1: 1.11" in reply
    assert "TP2: 1.115" in reply
    assert "SwiftChart: No validated buy yet." in reply
    assert "NO ENTRY YET" not in reply
    assert "persisted" not in reply.lower()
    assert "cached" not in reply.lower()


@pytest.mark.parametrize(
    "price,expected,forbidden",
    [
        (4573.555, "Confirmed supply at 4677.75–4687.13 is above current price", "Price is near"),
        (4670.0, "Price is near confirmed supply at 4677.75–4687.13", "is above current price"),
        (4680.0, "Price is inside confirmed supply at 4677.75–4687.13", "Price is near"),
    ],
)
def test_xauusd_zone_proximity_is_mathematical(price, expected, forbidden):
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=xau_snapshot(price=price), signals=[]),
        forex_open=lambda: True,
        zone_near_percent=0.003,
    )

    result = asyncio.run(builder.build("Analyze XAUUSD"))

    assert expected in result.prompt_block
    assert forbidden not in result.prompt_block


def test_zone_near_threshold_is_configurable():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=xau_snapshot(price=4670.0), signals=[]),
        forex_open=lambda: True,
        zone_near_percent=0.001,
    )

    result = asyncio.run(builder.build("Analyze XAUUSD"))

    assert "Confirmed supply at 4677.75–4687.13 is above current price" in result.prompt_block
    assert "Price is near" not in result.prompt_block


def test_exact_distant_xau_supply_does_not_leak_into_buy_opportunity_answer():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=xau_snapshot(), signals=[]),
        forex_open=lambda: True,
    )

    result = asyncio.run(builder.build("Find an XAUUSD buy opportunity"))
    reply = result.compact_reply

    assert reply.startswith("XAUUSD — WAIT")
    assert "Last: 4573.56" in reply
    assert "No confirmed buy yet." in reply
    assert "Buy condition:" in reply
    assert "demand/support area must form or hold" in reply
    assert "4677.75" not in reply
    assert "near" not in reply.lower()
    assert "New context" not in reply
    assert "strength 92" not in reply


def test_bearish_bias_allows_coherent_countertrend_buy_watch():
    snapshot = xau_snapshot(
        buy_zones=[{
            "side": "DEMAND", "low": 4558.0, "high": 4565.0,
            "state": "CONFIRMED", "strength": 84,
        }],
        levels={
            "confirmation": 4580.0,
            "invalidation": 4550.0,
            "target_1": 4600.0,
            "target_2": 4625.0,
        },
    )
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=snapshot, signals=[]), forex_open=lambda: True,
    )

    result = asyncio.run(builder.build("Show me an XAUUSD buy opportunity"))
    reply = result.compact_reply

    assert reply.startswith("XAUUSD — COUNTERTREND BUY WATCH")
    assert "Buy zone: 4558.00–4565.00" in reply
    assert "reclaim 4580.00" in reply
    assert "Invalidation: 4550.00" in reply
    assert "TP1: 4600.00" in reply
    assert "TP2: 4625.00" in reply
    assert "countertrend opportunity until bearish structure is broken" in reply
    assert "Sell zone" not in reply


def test_contradictory_buy_levels_are_rejected_instead_of_reused():
    snapshot = xau_snapshot(
        buy_zones=[{
            "side": "DEMAND", "low": 4558.0, "high": 4565.0,
            "state": "CONFIRMED",
        }],
        # These are bearish-side levels and are invalid for a buy plan.
        levels={
            "confirmation": 4550.0,
            "invalidation": 4692.0,
            "target_1": 4520.0,
            "target_2": 4500.0,
        },
    )
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=snapshot, signals=[]), forex_open=lambda: True,
    )

    reply = asyncio.run(builder.build("Find an XAUUSD buy opportunity")).compact_reply

    assert reply.startswith("XAUUSD — WAIT")
    assert "Invalidation: 4692.00" not in reply
    assert "TP1: 4520.00" not in reply
    assert "TP2: 4500.00" not in reply


def test_smart_context_closed_market_requires_revalidation():
    builder = SmartResponseContextBuilder(
        SmartContextTools(snapshot=smart_snapshot(), signals=[validated_long_signal()]),
        forex_open=lambda: False,
    )

    result = asyncio.run(builder.build("Analyze EURUSD"))

    assert "Market: CLOSED" in result.prompt_block
    assert "NO ENTRY YET" in result.prompt_block
    assert "Wait for market reopen and entry revalidation" in result.prompt_block
    assert "BUY LIMIT" not in result.prompt_block


def test_smart_context_reports_only_changed_context_after_baseline():
    tools = SmartContextTools(snapshot=smart_snapshot(), signals=[validated_long_signal()])
    builder = SmartResponseContextBuilder(tools, forex_open=lambda: True)
    first = asyncio.run(builder.build("Analyze EURUSD"))
    assert "New context:" not in first.prompt_block

    tools.snapshot = smart_snapshot(
        decision="WAIT_FOR_RETEST",
        bias="BEARISH",
        bias_reason="Bearish BOS confirmed",
        htf_context="NEUTRAL",
    )
    second = asyncio.run(builder.build("Analyze EURUSD", previous=first.state))

    assert "New context:" not in second.prompt_block
    assert "SwiftChart decision changed" in second.changes
    assert "Bias, BOS/structure, or HTF context changed" in second.changes


def test_different_market_states_produce_materially_different_specific_explanations():
    weak_tools = SmartContextTools(
        snapshot=smart_snapshot(
            decision="NO_TRADE",
            current_price=1.12,
            bias="BEARISH",
            bias_reason="Latest bearish BOS is pushing price back toward demand",
            htf_context="BULLISH",
        ),
        signals=[],
    )
    weak_tools.strength = {"horizon": "24H", "strength": {"EUR": 52, "USD": 49}}
    weak_tools.volume = {
        "poc": 1.10, "value_area_high": 1.11, "value_area_low": 1.09, "delta_percentage": 1,
    }
    strong_tools = SmartContextTools(
        snapshot=smart_snapshot(
            current_price=1.1005,
            bias_reason="Bullish displacement confirmed the break above prior structure",
            buy_zones=[{
                "side": "DEMAND", "low": 1.1, "high": 1.101,
                "state": "CONFIRMED", "strength": 86, "touch_count": 1,
            }],
        ),
        signals=[validated_long_signal()],
    )
    strong_tools.strength = {"horizon": "24H", "strength": {"EUR": 82, "USD": 31}}

    weak = asyncio.run(SmartResponseContextBuilder(weak_tools, forex_open=lambda: True).build("Analyze EURUSD"))
    strong = asyncio.run(SmartResponseContextBuilder(strong_tools, forex_open=lambda: True).build("Analyze EURUSD"))

    assert "Latest bearish BOS is pushing price back toward demand" in weak.prompt_block
    assert "EUR and USD strength are nearly even (52 vs 49)" in weak.prompt_block
    assert "Price is above volume value-area high 1.11" in weak.prompt_block
    assert "Price is inside confirmed demand at 1.1–1.101" in strong.prompt_block
    assert "strength 86" not in strong.prompt_block
    assert "EUR leads USD by 51 strength points (82 vs 31)" in strong.prompt_block
    assert "Bullish displacement confirmed the break above prior structure" in strong.prompt_block
    assert weak.prompt_block != strong.prompt_block
    for generic in ("wait for confirmation", "market conditions may change", "revalidate structure and risk"):
        assert generic not in weak.prompt_block.lower()
        assert generic not in strong.prompt_block.lower()


def test_grok_is_not_called_for_non_current_request(tmp_path):
    calls = 0

    def factory(**kwargs):
        nonlocal calls
        calls += 1
        return FailureClient()

    client = GrokContextClient(settings(tmp_path), client_factory=factory)

    assert not needs_current_context("Calculate risk for entry 100 and stop 95")
    assert asyncio.run(client.fetch("Calculate risk for entry 100 and stop 95")) is None
    assert calls == 0


def test_grok_failure_does_not_block_hermes_turn(tmp_path):
    calls: list[dict] = []

    class NoContext:
        async def fetch(self, message):
            return None

    class WorkingOrchestrator:
        async def respond(self, **kwargs):
            calls.append(kwargs)
            return {"final_response": "Bedrock still answered", "messages": []}

    service = TradingAgentService(
        settings(tmp_path),
        grok=NoContext(),
        orchestrator=WorkingOrchestrator(),
        sessions=ConversationStore(tmp_path / "grok-fallback.db"),
        response_context=NoSmartContext(),
        tool_executor=EmptyToolExecutor(),
    )

    response = asyncio.run(
        service.handle_message(chat_id=99, user_id=42, text="Latest breaking BTC news")
    )

    assert response == "Bedrock still answered"
    assert calls[0]["current_context"] is None


@pytest.mark.parametrize("message,asset", [("Analyze SOLUSDT", "SOL"), ("What about Dogecoin?", "DOGE"), ("Scan $XRP", "XRP")])
def test_unsupported_crypto_is_rejected_before_grok_or_hermes(tmp_path, message, asset):
    class RecordingGrok:
        def __init__(self):
            self.calls = []

        async def fetch(self, text):
            self.calls.append(text)
            return None

    class RecordingOrchestrator:
        def __init__(self):
            self.calls = []

        async def respond(self, **kwargs):
            self.calls.append(kwargs)
            return {"final_response": "unexpected", "messages": []}

    grok = RecordingGrok()
    orchestrator = RecordingOrchestrator()
    service = TradingAgentService(
        settings(tmp_path),
        grok=grok,
        orchestrator=orchestrator,
        sessions=ConversationStore(tmp_path / "scope.db"),
        response_context=NoSmartContext(),
    )

    response = asyncio.run(service.handle_message(chat_id=99, user_id=42, text=message))

    assert response.startswith(f"{asset} is not supported")
    assert "BTC, ETH, and HYPE" in response
    assert grok.calls == []
    assert orchestrator.calls == []


@pytest.mark.parametrize("asset", sorted(ALLOWED_CRYPTO_ASSETS))
def test_allowlisted_crypto_reaches_the_agent(asset, tmp_path):
    class NoContext:
        async def fetch(self, message):
            return None

    class RecordingOrchestrator:
        def __init__(self):
            self.calls = []

        async def respond(self, **kwargs):
            self.calls.append(kwargs)
            return {"final_response": "supported", "messages": []}

    orchestrator = RecordingOrchestrator()
    service = TradingAgentService(
        settings(tmp_path),
        grok=NoContext(),
        orchestrator=orchestrator,
        sessions=ConversationStore(tmp_path / f"{asset.lower()}-scope.db"),
        response_context=NoSmartContext(),
        tool_executor=EmptyToolExecutor(),
    )

    response = asyncio.run(service.handle_message(chat_id=99, user_id=42, text=f"Analyze {asset}USDT"))

    assert response == "supported"
    assert orchestrator.calls[0]["message"] == f"Analyze {asset}USDT"


@pytest.mark.parametrize(
    "message",
    [
        "How strong is USD today?",
        "Show me EUR/USD",
        "Give me a link to the EURUSD setup",
    ],
)
def test_forex_and_normal_language_are_not_misclassified_as_crypto(message):
    assert unsupported_crypto_asset_from_message(message) is None


def test_conversation_state_is_isolated_by_chat_and_user(tmp_path):
    store = ConversationStore(tmp_path / "agent.db", max_messages=3)
    store.replace_history("telegram:1:10", [{"role": "user", "content": "one"}])
    store.replace_history("telegram:2:20", [{"role": "user", "content": "two"}])

    assert store.get_history("telegram:1:10")[0]["content"] == "one"
    assert store.get_history("telegram:2:20")[0]["content"] == "two"
    store.reset("telegram:1:10")
    assert store.get_history("telegram:1:10") == []
    assert store.get_history("telegram:2:20") != []


def test_forex_scan_tool_reads_persisted_results_without_running_scanner(monkeypatch):
    from app.trading_agent import tools as agent_tools
    from app.forex import scanner as forex_scanner

    monkeypatch.setattr(agent_tools, "list_signals", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        forex_scanner,
        "scan_forex",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("scanner must not run")),
    )

    result = asyncio.run(SwiftChartReadOnlyTools().scan_forex({"timeframe": "1H"}))

    assert result["mode"] == "persisted_read_only"
    assert result["count"] == 0


@pytest.mark.parametrize("symbol", sorted(SUPPORTED_FOREX_PAIRS))
def test_forex_scan_accepts_every_current_swiftchart_pair(monkeypatch, symbol):
    from app.trading_agent import tools as agent_tools

    monkeypatch.setattr(agent_tools, "list_signals", lambda *args, **kwargs: [])

    result = asyncio.run(SwiftChartReadOnlyTools().scan_forex({"symbol": symbol, "timeframe": "1H"}))

    assert result["market_type"] == "forex"
    assert result["symbol"] == symbol


def test_crypto_scan_tool_does_not_start_scanner_refresh(monkeypatch):
    from app.trading_agent import tools as agent_tools
    from app.services import scanner

    scanner._scan_cache.clear()
    monkeypatch.setattr(
        scanner,
        "trigger_top_ideas_refresh",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("refresh must not start")),
    )
    monkeypatch.setattr(agent_tools, "read_cached_top_ideas", scanner.read_cached_top_ideas)

    result = asyncio.run(SwiftChartReadOnlyTools().scan_crypto({"exchange": "hyperliquid", "timeframe": "4h"}))

    assert result["ideas"] == []
    assert "did not start a scan" in result["message"]


def test_crypto_scan_returns_only_btc_eth_hype(monkeypatch):
    from app.trading_agent import tools as agent_tools

    monkeypatch.setattr(
        agent_tools,
        "read_cached_top_ideas",
        lambda *args, **kwargs: {
            "ideas": [{"symbol": symbol} for symbol in ("BTCUSDT", "SOLUSDT", "ETHUSDT", "HYPEUSDT")],
            "pending_setups": [{"symbol": "DOGEUSDT"}, {"symbol": "BTCUSDT"}],
            "scan_stats": {},
            "refreshing": False,
            "message": None,
        },
    )

    result = asyncio.run(SwiftChartReadOnlyTools().scan_crypto({"timeframe": "4h"}))

    assert [item["symbol"] for item in result["ideas"]] == ["BTCUSDT", "ETHUSDT", "HYPEUSDT"]
    assert [item["symbol"] for item in result["pending_setups"]] == ["BTCUSDT"]


def test_unsupported_crypto_tool_request_fails_before_market_data(monkeypatch):
    from app.trading_agent import tools as agent_tools

    async def must_not_fetch(*args, **kwargs):
        raise AssertionError("market data must not be called")

    monkeypatch.setattr(agent_tools, "get_candles_cached", must_not_fetch)

    with pytest.raises(UnsupportedMarket, match="SOL is not supported"):
        asyncio.run(SwiftChartReadOnlyTools().get_market_snapshot({"symbol": "SOLUSDT"}))


def test_active_trades_filter_non_allowlisted_crypto(monkeypatch):
    from app.trading_agent import tools as agent_tools

    monkeypatch.setattr(
        agent_tools,
        "list_active_crypto_trades",
        lambda **kwargs: [{"symbol": symbol} for symbol in ("SOLUSDT", "BTCUSDT", "HYPEUSDT")],
    )
    monkeypatch.setattr(agent_tools, "list_signals", lambda *args, **kwargs: [])

    result = asyncio.run(SwiftChartReadOnlyTools().get_active_trades({"market_type": "all"}))

    assert [item["symbol"] for item in result["crypto"]] == ["BTCUSDT", "HYPEUSDT"]


def test_trade_history_includes_forex_context_and_filters_crypto(monkeypatch):
    from app.trading_agent import tools as agent_tools

    forex_signal = SimpleNamespace(symbol="EURUSD", direction="LONG", status="TP2_HIT")
    monkeypatch.setattr(agent_tools, "list_signals", lambda *args, **kwargs: [forex_signal])
    monkeypatch.setattr(
        agent_tools,
        "query_trade_history",
        lambda *args, **kwargs: {
            "records": [{"symbol": "DOGEUSDT"}, {"symbol": "ETHUSDT"}],
            "page": 1,
            "limit": 250,
            "total": 2,
            "pages": 1,
            "sort": "desc",
        },
    )

    result = asyncio.run(SwiftChartReadOnlyTools().get_trade_history({"market_type": "all"}))

    assert result["forex"]["records"] == [forex_signal]
    assert result["crypto"]["records"] == [{"symbol": "ETHUSDT"}]


def test_calculate_risk_uses_read_only_swiftchart_sizing():
    result = asyncio.run(
        SwiftChartReadOnlyTools().calculate_risk(
            {"account_size": 10_000, "risk_percent": 1, "entry": 100, "stop_loss": 95}
        )
    )

    assert result["risk_amount"] == 100
    assert result["position_size_units"] == 20
    assert result["read_only"] is True


def test_volume_profile_service_matches_existing_v2_fixtures():
    fixture_path = Path("tradingview/tests/fixtures/volume_profile_v2_cases.json")
    fixtures = json.loads(fixture_path.read_text())
    for case in fixtures["profile_cases"]:
        import pandas as pd

        actual = calculate_volume_profile(
            pd.DataFrame(case["bars"]),
            rows=case["rows"],
            minimum_tick=case["mintick"],
            value_area_percent=case["value_area_percent"],
        )
        assert actual["available"] is case["expected"]["available"]
        for field in ("poc", "vah", "val", "delta_percent"):
            expected = case["expected"][field]
            assert actual[field] is None if expected is None else math.isclose(actual[field], expected, abs_tol=1e-12)


def test_existing_alert_bot_keeps_its_own_token_and_has_no_agent_text_handler(monkeypatch, tmp_path):
    import bot.main as alert_bot

    monkeypatch.setattr(alert_bot, "init_db", lambda: None)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "654321:EXISTING_ALERT_TEST_TOKEN")
    alert_application = alert_bot.build_application()
    agent_application = build_trading_agent_application(settings=settings(tmp_path), service=FakeService())
    alert_handlers = [handler for group in alert_application.handlers.values() for handler in group]

    assert alert_application.bot.token == "654321:EXISTING_ALERT_TEST_TOKEN"
    assert agent_application.bot.token == "123456:TRADING_AGENT_TEST_TOKEN"
    assert not any(isinstance(handler, MessageHandler) for handler in alert_handlers)
    assert all(handler.callback is not handle_text for handler in alert_handlers)
