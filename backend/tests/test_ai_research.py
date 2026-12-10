"""Comprehensive tests for the shared OpenRouter AI Research Engine (Scan + Sentinel)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import httpx
import numpy as np
import pandas as pd

from app.config import Settings
from app.main import app
from app.models.schemas import RiskSettings
from app.services.ai_research import (
    AI_RESEARCH_SCHEMA_VERSION,
    AIResearchService,
    AIResearchStore,
    OpenRouterClient,
    build_verified_evidence_bundle,
    get_knowledge_base_version,
    is_eligible_for_ai_research,
    is_free_model,
    retrieve_research_context,
    signal_material_fingerprint,
    validate_llm_research,
)
from app.strategy.trade_ideas import analyze_dataframe


def _jto_fixture() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    fixture_path = Path(__file__).resolve().parents[2] / "frontend" / "src" / "dev" / "sentinelExperienceFixture.json"
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    jto = next(a for a in data["secondary_assets"] if a["symbol"] == "JTO")
    frame = next(f for f in jto["intelligence"]["frames"] if f["timeframe"] == "4h")
    idea = frame["candidates"][0]["idea"]
    return jto, frame, idea


def _scan_ready_idea(**overrides: Any) -> dict[str, Any]:
    base = {
        "symbol": "SOLUSDT",
        "timeframe": "4h",
        "exchange": "hyperliquid",
        "direction": "Long",
        "market_regime": "TRENDING_UP",
        "higher_timeframe_bias": "HTF_BULLISH",
        "setup_grade": "A+ Setup",
        "setup_score": 84.0,
        "confidence_score": 84.0,
        "entry_zone": [178.4, 181.2],
        "stop_loss": 171.6,
        "take_profit_1": 196.2,
        "take_profit_2": 210.8,
        "risk_reward_ratio": 3.8,
        "reason": "Price defended 4H support at 178.2 and reclaimed 180.0 with expanding volume. Stop anchor swing level: 174.5.",
        "invalid_condition": "Invalid if a 4H candle closes below 171.6.",
        "entry_status": "READY",
        "strategy_decision": "TRADE",
        "setup_family": "trend_continuation",
        "trend_alignment": "with-trend",
        "opportunity_key": "hyperliquid:SOLUSDT:4h:long:trend_continuation:2026-12-08T12:00:00+00:00",
        "reversal_confirmations": ["bullish market structure break", "volume-backed rejection at support"],
        "quantitative_evidence": {
            "profit_targets": {
                "tp1": {"price": 196.2, "rr": 2.0, "basis": "Signal close plus 2.0 ATR."},
                "tp2": {"price": 210.8, "rr": 3.8, "basis": "Signal close plus 3.8 ATR."},
                "rr_basis": "Entry-zone midpoint; price distance before fees and slippage.",
            },
            "stop_loss_placement": {
                "stop_loss": 171.6,
                "anchor_level": 174.5,
                "basis": "Below structural swing 174.5 minus volatility buffer.",
            },
        },
    }
    base.update(overrides)
    return base


def _valid_llm_json_for_scan() -> str:
    return json.dumps({
        "paragraphs": [
            "SOLUSDT on Hyperliquid perpetuals presents a with-trend long continuation setup on the 4-hour chart, aligned with a bullish higher-timeframe bias and an established upward market structure. Buyers defended 4-hour support at $178.2 and reclaimed $180.0 on expanding volume, confirming sustained demand rather than a late breakout chase.",
            "The confirmed entry zone spans $178.4 to $181.2, centered near $179.8, giving disciplined proximity to defended demand while preserving an attractive risk-to-reward profile. Technical confirmations include a bullish market structure break alongside volume-backed rejection at support, reinforcing buyer control while the move remains constructive.",
            "Upside objectives scale out at $196.2 for TP1 at 2.0R based on a 2.0 ATR extension from the signal close, and $210.8 for TP2 at 3.8R based on a 3.8 ATR extension. Protective downside risk sits at the $171.6 stop loss anchored beneath the $174.5 structural swing low plus a volatility buffer, with a 4-hour candle close below $171.6 invalidating the thesis alongside standard funding and broader crypto volatility risks.",
        ]
    })


def _make_service(
    tmp_path: Path,
    handler,
    *,
    api_key: str = "test-openrouter-key",
    model: str = "meta/muse-ember-1.1:free",
    **setting_overrides: Any,
) -> AIResearchService:
    settings = Settings(
        openrouter_api_key=api_key,
        openrouter_model=model,
        openrouter_enabled=True,
        openrouter_allow_paid_models=setting_overrides.pop("openrouter_allow_paid_models", False),
        openrouter_max_retries=setting_overrides.pop("openrouter_max_retries", 0),
        openrouter_retry_backoff_seconds=0.0,
        openrouter_rate_limit_per_minute=setting_overrides.pop("openrouter_rate_limit_per_minute", 12),
        openrouter_daily_request_budget=setting_overrides.pop("openrouter_daily_request_budget", 200),
        ai_research_database=str(tmp_path / "ai_research.db"),
        **setting_overrides,
    )
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport)
    client = OpenRouterClient(settings=settings, http_client=http_client)
    store = AIResearchStore(db_path=tmp_path / "ai_research.db")
    return AIResearchService(settings=settings, store=store, client=client)


def test_strict_activation_gate_blocks_unconfirmed_developing_rejected_and_watchlist(tmp_path: Path):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": _valid_llm_json_for_scan()}}]})

    service = _make_service(tmp_path, handler)

    blocked_cases = [
        (_scan_ready_idea(entry_status="WAIT_FOR_RETEST", strategy_decision="WAIT_FOR_RETEST"), "scan", None),
        (_scan_ready_idea(entry_status="REJECTED_EXHAUSTED", strategy_decision="NO_TRADE"), "scan", None),
        (_scan_ready_idea(strategy_decision="SHADOW"), "scan", None),
        (_scan_ready_idea(setup_score=58.0, confidence_score=58.0), "scan", None),
        (_scan_ready_idea(direction="Short"), "sentinel", {"qualified": True, "stale": False, "state": "ESTABLISHED"}),
        (_scan_ready_idea(), "sentinel", {"qualified": False, "stale": False, "state": "WATCHLIST"}),
        (_scan_ready_idea(), "sentinel", {"qualified": True, "stale": True, "state": "ESTABLISHED"}),
        (_scan_ready_idea(), "sentinel", {"qualified": True, "stale": False, "state": "EXCLUDED"}),
    ]

    for idea, source, asset in blocked_cases:
        eligible, _ = is_eligible_for_ai_research(idea, source=source, sentinel_asset=asset)
        assert eligible is False
        result = asyncio.run(service.generate_for_signal(idea, source=source, sentinel_asset=asset))
        assert result is None

    assert calls == 0, "LLM must never be invoked for developing, rejected, shadow, stale, or watchlist assets."


def test_openrouter_muse_success_shared_cache_and_material_change_regeneration(tmp_path: Path):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers["authorization"] == "Bearer test-openrouter-key"
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "meta/muse-ember-1.1:free"
        assert body["reasoning"] == {"effort": "low"}
        assert body["provider"] == {"data_collection": "deny"}
        user_payload = json.loads(body["messages"][1]["content"])
        assert "swiftchart_intelligence_context" in user_payload
        assert user_payload["swiftchart_intelligence_context"]["knowledge_base_version"] == get_knowledge_base_version()
        assert "sentinel_qualification" not in user_payload["swiftchart_intelligence_context"]
        return httpx.Response(
            200,
            json={
                "model": "meta/muse-ember-1.1:free",
                "usage": {"prompt_tokens": 1180, "completion_tokens": 1240, "total_tokens": 2420},
                "choices": [{"message": {"content": _valid_llm_json_for_scan()}}],
            },
        )

    service = _make_service(tmp_path, handler)
    idea = _scan_ready_idea()

    first = asyncio.run(service.generate_for_signal(idea, source="scan"))
    assert first is not None
    assert first.schema_version == AI_RESEARCH_SCHEMA_VERSION
    assert first.status == "completed"
    assert first.is_ai_generated is True
    assert first.cached is False
    assert first.model == "meta/muse-ember-1.1:free"
    assert first.report is not None
    assert first.report.title == "AI Research Insight"
    assert 3 <= len(first.report.paragraphs) <= 4
    assert 100 <= first.report.word_count <= 300
    assert first.token_usage.total_tokens == 2420
    assert first.token_usage.estimated_cost_usd == 0.0
    assert first.quantitative_snapshot["stop_loss"] == 171.6
    assert calls == 1

    # Second call with identical material parameters hits shared cache -> 0 new LLM calls.
    second = asyncio.run(service.generate_for_signal(idea, source="scan"))
    assert second is not None
    assert second.cached is True
    assert second.fingerprint == first.fingerprint
    assert calls == 1

    # Material quantitative change alters fingerprint and triggers regeneration.
    changed = _scan_ready_idea(stop_loss=170.8)
    assert signal_material_fingerprint(changed, source="scan") != first.fingerprint
    third = asyncio.run(service.generate_for_signal(changed, source="scan"))
    assert third is not None
    assert third.fingerprint != first.fingerprint
    assert calls == 2

    usage = service.usage_summary()
    assert usage["openrouter_calls"] == 2
    assert usage["cache_hits"] == 1
    assert usage["cached_reports"] == 1
    assert usage["estimated_cost_usd"] == 0.0


def test_singleflight_prevents_duplicate_concurrent_openrouter_requests(tmp_path: Path):
    calls = 0

    async def run_test():
        nonlocal calls

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={
                    "model": "meta/muse-ember-1.1:free",
                    "usage": {"prompt_tokens": 900, "completion_tokens": 900, "total_tokens": 1800},
                    "choices": [{"message": {"content": _valid_llm_json_for_scan()}}],
                },
            )

        service = _make_service(tmp_path, handler)
        idea = _scan_ready_idea()
        s1 = service.schedule_for_signal(idea, source="scan")
        s2 = service.schedule_for_signal(idea, source="scan")
        assert s1 is True
        assert s2 is False
        await asyncio.gather(*list(service._inflight.values()))
        assert calls == 1

    asyncio.run(run_test())


def test_no_automatic_paid_model_fallback_and_provider_error_fallback(tmp_path: Path):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="Service Unavailable")

    # Paid model blocked before any HTTP call.
    assert is_free_model("meta/muse-ember-1.1:free") is True
    assert is_free_model("openrouter/free") is True
    assert is_free_model("openai/gpt-4o") is False

    paid_service = _make_service(tmp_path / "paid", handler, model="openai/gpt-4o", openrouter_allow_paid_models=False)
    res_paid = asyncio.run(paid_service.generate_for_signal(_scan_ready_idea(), source="scan"))
    assert res_paid is not None
    assert res_paid.status == "fallback"
    assert res_paid.is_ai_generated is False
    assert calls == 0

    # HTTP 503 fails gracefully into deterministic fallback without raising.
    err_service = _make_service(tmp_path / "err", handler, model="meta/muse-ember-1.1:free")
    res_err = asyncio.run(err_service.generate_for_signal(_scan_ready_idea(), source="scan"))
    assert res_err is not None
    assert res_err.status == "fallback"
    assert res_err.report is not None
    assert res_err.report.title == "AI Research Insight"
    assert 3 <= len(res_err.report.paragraphs) <= 4
    assert calls == 1


def test_rate_limit_and_daily_budget_trigger_deterministic_fallback(tmp_path: Path):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "model": "meta/muse-ember-1.1:free",
                "usage": {"prompt_tokens": 800, "completion_tokens": 850, "total_tokens": 1650},
                "choices": [{"message": {"content": _valid_llm_json_for_scan()}}],
            },
        )

    service = _make_service(tmp_path, handler, openrouter_rate_limit_per_minute=1, openrouter_daily_request_budget=1)
    first = asyncio.run(service.generate_for_signal(_scan_ready_idea(opportunity_key="sig-1"), source="scan"))
    assert first is not None and first.status == "completed"
    assert calls == 1

    second = asyncio.run(service.generate_for_signal(_scan_ready_idea(opportunity_key="sig-2"), source="scan"))
    assert second is not None and second.status == "fallback"
    assert "rate limit" in (second.fallback_reason or "").lower()
    assert calls == 1


def test_validator_rejects_fabricated_prices_wrong_direction_jargon_and_leaked_secrets():
    jto, frame, idea = _jto_fixture()
    bundle = build_verified_evidence_bundle(idea, source="sentinel", sentinel_asset=jto, analysis_context=frame)
    valid_paragraphs = json.loads(_valid_llm_json_for_scan())["paragraphs"]

    # 1. Fabricated dollar figure ($9.99 is not in JTO evidence) -> rejected.
    bad_price = {
        "paragraphs": [
            "JTO trades in a clean 4-hour range between $3.31 and $4.02 with supportive higher-timeframe momentum.",
            "Buyers reclaimed $3.28 after sweeping $3.21, backed by $12.1M Orca Whirlpool liquidity and $16.4M 24-hour volume.",
            "Entry spans $3.34 to $3.41 with TP1 at $3.74, TP2 at $9.99 against an invented resistance zone, and stop at $3.18 with risks around support failure.",
        ]
    }
    rep, issues = validate_llm_research(json.dumps(bad_price), bundle)
    assert rep is None
    assert any("9.99" in issue or "Fabricated" in issue for issue in issues)

    # 2. Contradictory direction -> rejected.
    bad_dir = {"paragraphs": list(valid_paragraphs)}
    bad_dir["paragraphs"][0] = (
        "JTO looks weak here so traders should enter short on a short setup despite range support at $3.31 and $12.1M pool depth."
    )
    rep2, issues2 = validate_llm_research(json.dumps(bad_dir), bundle)
    assert rep2 is None
    assert any("direction" in issue.lower() for issue in issues2)

    # 3. Internal engineering jargon & secret leak -> rejected.
    bad_jargon = {
        "paragraphs": [
            "JTO displays HTF_BULLISH alignment inside a RANGE_BOUND structure with TRADE_ALLOWED active for this long setup.",
            "Entry sits between $3.34 and $3.41 with $12.1M liquidity and $16.4M volume supporting the bullish reclaim after sweeping $3.21.",
            "TP1 targets $3.74 and TP2 targets $4.02 with stop loss at $3.18; this guaranteed trade uses sk-or-v1-secret for commentary.",
        ]
    }
    rep3, issues3 = validate_llm_research(json.dumps(bad_jargon), bundle)
    assert rep3 is None
    assert any("engineering terminology" in issue.lower() for issue in issues3)
    assert any("prohibited" in issue.lower() for issue in issues3)


def test_jto_fixture_deterministic_fallback_includes_onchain_evidence(tmp_path: Path):
    jto, frame, idea = _jto_fixture()
    service = _make_service(tmp_path, lambda req: httpx.Response(500), api_key="")
    envelope = asyncio.run(
        service.generate_for_signal(idea, source="sentinel", sentinel_asset=jto, analysis_context=frame)
    )
    assert envelope is not None
    assert envelope.status == "fallback"
    assert envelope.report is not None
    assert envelope.report.title == "AI Research Insight"
    assert 3 <= len(envelope.report.paragraphs) <= 4
    narrative = envelope.report.narrative
    assert "$12.10M" in narrative
    assert "21.2%" in narrative
    assert "$3.74" in narrative
    assert "$4.02" in narrative
    assert "HTF_BULLISH" not in narrative
    assert "RANGE_BOUND" not in narrative


def test_real_strategy_outputs_retain_quantitative_evidence_without_changing_rules():
    idx = pd.date_range("2026-09-01", periods=260, freq="4h", tz="UTC")
    base = 100.0 + np.linspace(0, 28, 260) + np.sin(np.linspace(0, 22, 260)) * 2.2
    base[-10:] = np.array([127.0, 126.2, 125.1, 124.4, 123.9, 124.2, 124.8, 125.1, 125.4, 125.7])
    df = pd.DataFrame({
        "timestamp": idx,
        "open": base - 0.35,
        "high": base + 0.9,
        "low": base - 0.9,
        "close": base,
        "volume": np.linspace(1_000_000, 1_900_000, 260),
    })
    htf_idx = pd.date_range("2026-01-01", periods=260, freq="1D", tz="UTC")
    htf_close = 80.0 + np.linspace(0, 45, 260)
    htf_df = pd.DataFrame({
        "timestamp": htf_idx,
        "open": htf_close - 0.5,
        "high": htf_close + 1.2,
        "low": htf_close - 1.2,
        "close": htf_close,
        "volume": np.full(260, 5_000_000.0),
    })

    result = analyze_dataframe("TESTUSDT", "4h", "hyperliquid", df, RiskSettings(), [htf_df])
    for idea in result.trade_ideas:
        assert isinstance(idea.quantitative_evidence, dict)
        assert idea.quantitative_evidence["schema_version"] == "swiftchart-quant-evidence-v1"
        assert "profit_targets" in idea.quantitative_evidence
        assert "stop_loss_placement" in idea.quantitative_evidence
        assert "entry_selection" in idea.quantitative_evidence
        assert "setup_scoring" in idea.quantitative_evidence


def test_api_research_routes_reject_unconfirmed_and_hide_credentials():
    client = TestClient(app)
    usage_resp = client.get("/api/research/usage")
    assert usage_resp.status_code == 200
    body = usage_resp.json()
    assert "model" in body
    assert "openrouter_api_key" not in json.dumps(body).lower()
    assert "sk-or-" not in json.dumps(body).lower()

    missing_resp = client.post(
        "/api/research/signal",
        json={"source": "scan", "symbol": "NONEXISTENTUSDT", "timeframe": "4h"},
    )
    assert missing_resp.status_code == 404


def test_knowledge_base_selective_retrieval_privacy_and_cache_versioning():
    jto, frame, jto_idea = _jto_fixture()
    scan_idea = _scan_ready_idea()

    # Selective retrieval: Sentinel gets sentinel_qualification + range_mean_reversion; Scan omits sentinel_qualification.
    jto_bundle = build_verified_evidence_bundle(jto_idea, source="sentinel", sentinel_asset=jto, analysis_context=frame)
    jto_ctx = retrieve_research_context(jto_bundle)
    assert jto_ctx["knowledge_base_version"] == get_knowledge_base_version()
    assert "sentinel_qualification" in jto_ctx
    assert "range" in jto_ctx["applicable_market_regime"]["label"].lower()
    assert "range mean reversion" in jto_ctx["applicable_setup_type"]["label"].lower()
    assert jto_ctx["target_rationale"]["retained_basis_present"] == {"tp1": False, "tp2": False}

    scan_bundle = build_verified_evidence_bundle(scan_idea, source="scan")
    scan_ctx = retrieve_research_context(scan_bundle)
    assert "sentinel_qualification" not in scan_ctx
    assert "uptrend" in scan_ctx["applicable_market_regime"]["label"].lower()
    assert scan_ctx["target_rationale"]["retained_basis_present"] == {"tp1": True, "tp2": True}

    # Privacy guarantee: no proprietary source code or credentials appear in retrieved context.
    serialized = json.dumps([jto_ctx, scan_ctx]).lower()
    for forbidden in ("def _score_setup", "sk-or-v1-", "openrouter_api_key", "select * from"):
        assert forbidden not in serialized

    # Cache versioning: bumping knowledge_base_version alters the cache key fingerprint.
    fp_v1 = signal_material_fingerprint(scan_idea, source="scan", knowledge_base_version="swiftchart-kb-v1")
    fp_v2 = signal_material_fingerprint(scan_idea, source="scan", knowledge_base_version="swiftchart-kb-v2")
    assert fp_v1 != fp_v2


def test_point_in_time_anti_lookahead_and_single_target_execution_fidelity():
    # 1. Pre-audit historical signal (2026-06-03 < 2026-07-21) must NOT receive post-signal audit figures or future trades.
    pre_audit_idea = _scan_ready_idea(
        market_regime="RANGE_BOUND",
        setup_family="range_mean_reversion",
        signal_candle_time="2026-06-03T00:00:00Z",
    )
    prior_and_future_trades = [
        {"closed_at": "2026-05-01T00:00:00Z", "setup_family": "range_mean_reversion", "pnl_r_multiple": 1.5},
        {"closed_at": "2026-05-08T00:00:00Z", "setup_family": "range_mean_reversion", "pnl_r_multiple": -1.0},
        {"closed_at": "2026-05-15T00:00:00Z", "setup_family": "range_mean_reversion", "pnl_r_multiple": 2.0},
        {"closed_at": "2026-05-22T00:00:00Z", "setup_family": "range_mean_reversion", "pnl_r_multiple": 1.5},
        {"closed_at": "2026-05-29T00:00:00Z", "setup_family": "range_mean_reversion", "pnl_r_multiple": -1.0},
        # Future trade closed AFTER signal timestamp must be strictly excluded!
        {"closed_at": "2026-06-04T00:00:00Z", "setup_family": "range_mean_reversion", "pnl_r_multiple": 99.0},
    ]
    pre_bundle = build_verified_evidence_bundle(pre_audit_idea, source="scan")
    pre_ctx = retrieve_research_context(pre_bundle, prior_closed_trades=prior_and_future_trades)
    hist = pre_ctx["historical_performance_context"]
    assert "audited_win_rate_pct" not in hist
    assert "audited_expectancy_r" not in hist
    assert hist["prior_audit_available"] is False
    assert hist["prior_completed_sample"] == 5
    assert hist["prior_avg_r"] == 0.6  # (1.5 - 1 + 2 + 1.5 - 1) / 5 == 0.6; 99.0 excluded!

    # 2. Post-audit signal (2026-12-08 > 2026-07-21) safely receives the prior audit figures.
    post_audit_idea = _scan_ready_idea(
        market_regime="RANGE_BOUND",
        setup_family="range_mean_reversion",
        signal_candle_time="2026-12-08T00:00:00Z",
    )
    post_bundle = build_verified_evidence_bundle(post_audit_idea, source="scan")
    post_ctx = retrieve_research_context(post_bundle)
    assert post_ctx["historical_performance_context"]["audited_win_rate_pct"] == 44.08

    # 3. Single-target (bounce_long, TP1 == TP2) execution fidelity checks.
    bounce_idea = _scan_ready_idea(
        setup_family="bounce_long",
        market_regime="TRENDING_DOWN",
        higher_timeframe_bias="HTF_BEARISH",
        entry_zone=[178.4, 178.4],
        stop_loss=171.6,
        take_profit_1=196.2,
        take_profit_2=196.2,
    )
    bounce_bundle = build_verified_evidence_bundle(bounce_idea, source="scan")
    assert bounce_bundle["target_execution"]["execution_mode"] == "single_target_full_exit"

    # Reject positive claim of 50% partial scaling on a single-target setup.
    bad_scaling = {
        "paragraphs": [
            "SOLUSDT offers a counter-trend capitulation bounce long inside an established downtrend after sweeping support at $178.2 and reclaiming $180.0 on expanding volume.",
            "The entry sits at $178.4 with buyers defending structure after selling exhaustion rather than chasing an extended relief rally.",
            "The trade scales 50% at TP1 of $196.2 and keeps a 50% runner while risk is capped at the $171.6 stop loss with a 4-hour close below $171.6 invalidating the setup.",
        ]
    }
    rep_bad, errs_bad = validate_llm_research(json.dumps(bad_scaling), bounce_bundle)
    assert rep_bad is None
    assert any("single-target" in e.lower() for e in errs_bad)

    # Accept negated phrasing ("without a separate runner") on a single-target setup.
    good_single = {
        "paragraphs": [
            "SOLUSDT offers a disciplined counter-trend capitulation bounce long inside an established downtrend after buyers defended $178.2 support and reclaimed $180.0 with expanding volume. This sequence signals trapped late sellers and short-term exhaustion rather than routine breakdown continuation.",
            "The entry sits at $178.4 where structure holds after measurable selling exhaustion, preserving clean risk-to-reward asymmetry without chasing a late relief rally into overhead supply. Participation behind the reclaim confirms buyers absorbed liquidation pressure cleanly inside the defended demand shelf.",
            "Risk is capped at the $171.6 stop anchored beneath the $174.5 structural swing low plus a volatility buffer, targeting a unified 100% full exit at $196.2 without a separate runner leg; a confirmed 4-hour candle close below $171.6 invalidates the bounce thesis alongside broader crypto volatility risks.",
        ]
    }
    rep_ok, errs_ok = validate_llm_research(json.dumps(good_single), bounce_bundle)
    assert rep_ok is not None and not errs_ok

    # Reject false automatic breakeven stop-move claim on dual-target setup.
    dual_bundle = build_verified_evidence_bundle(_scan_ready_idea(), source="scan")
    bad_be = {
        "paragraphs": [
            "SOLUSDT offers a with-trend long continuation after buyers defended $178.2 support and reclaimed $180.0 with expanding volume.",
            "The entry zone spans $178.4 to $181.2, anchoring execution to defended 4-hour demand rather than chasing extended price.",
            "The plan scales 50% at TP1 of $196.2 and automatically moves to breakeven for the runner toward $210.8, with risk capped at $171.6 and invalidation on a 4-hour close below $171.6.",
        ]
    }
    rep_be, errs_be = validate_llm_research(json.dumps(bad_be), dual_bundle)
    assert rep_be is None
    assert any("breakeven" in e.lower() for e in errs_be)


def test_api_research_signal_resolves_persisted_active_ready_scan_trade(monkeypatch, tmp_path: Path):
    """POST /api/research/signal must resolve canonical active READY Scan trades even when not in the latest 45-market cache."""
    from app.routes import ai_research as ai_research_routes

    service = _make_service(tmp_path, lambda req: httpx.Response(500), api_key="")
    monkeypatch.setattr(ai_research_routes, "get_ai_research_service", lambda: service)
    monkeypatch.setattr(ai_research_routes, "read_cached_top_ideas", lambda exch, tf: {"ideas": []})

    active_rows = [
        {
            "id": 41204,
            "symbol": "NEARUSDT",
            "timeframe": "4h",
            "exchange": "hyperliquid",
            "direction": "SHORT",
            "strategy_decision": "TRADE",
            "entry_status": "READY",
            "lifecycle_status": "active",
            "opportunity_key": "hyperliquid|NEARUSDT|4h|SHORT|trend_continuation|v1|2026-12-09T16:00:00+00:00",
            "entry_zone": None,
            "entry_zone_low": 2.728,
            "entry_zone_high": 2.746672,
            "stop_loss": 2.90112,
            "take_profit_1": 2.489214,
            "take_profit_2": 2.274307,
            "setup_family": "trend_continuation",
            "regime_label": "Strong Bearish",
            "setup_grade": "A+ Setup",
            "setup_score": 84.0,
            "created_at": "2026-12-09T16:05:00+00:00",
        },
        {
            "id": 41205,
            "symbol": "DEVUSDT",
            "timeframe": "4h",
            "exchange": "hyperliquid",
            "direction": "LONG",
            "strategy_decision": "NO_TRADE",
            "entry_status": "DEVELOPING",
            "lifecycle_status": "active",
            "opportunity_key": "hyperliquid|DEVUSDT|4h|LONG|trend_continuation|v1|2026-12-09T16:00:00+00:00",
            "entry_zone_low": 10.0,
            "entry_zone_high": 10.2,
            "stop_loss": 9.5,
            "take_profit_1": 11.0,
            "take_profit_2": 12.0,
        },
    ]
    monkeypatch.setattr(ai_research_routes, "list_active_crypto_trades", lambda **kwargs: active_rows)

    client = TestClient(app)
    ok_resp = client.post(
        "/api/research/signal",
        json={
            "source": "scan",
            "signal_id": "hyperliquid|NEARUSDT|4h|SHORT|trend_continuation|v1|2026-12-09T16:00:00+00:00",
            "symbol": "NEAR/USDT",
            "timeframe": "4h",
            "exchange": "hyperliquid",
        },
    )
    assert ok_resp.status_code == 200
    payload = ok_resp.json()
    assert payload["symbol"] == "NEARUSDT"
    assert payload["status"] in {"generating", "completed", "fallback"}

    # Developing/NO_TRADE active row must still be rejected with 404.
    dev_resp = client.post(
        "/api/research/signal",
        json={"source": "scan", "symbol": "DEV/USDT", "timeframe": "4h", "exchange": "hyperliquid"},
    )
    assert dev_resp.status_code == 404


def test_fresh_manual_analyze_ready_signal_resolves_before_telegram_dispatch(monkeypatch, tmp_path: Path):
    """Fresh manual GET /api/analyze READY signals must resolve via POST /api/research/signal even before Telegram dispatch."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.models.schemas import TradeIdea
    from app.routes import ai_research as ai_research_routes, markets as market_routes
    from app.utils.database import init_db
    from app.config import get_settings

    main_db = tmp_path / "manual_scan_main.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{main_db}")
    monkeypatch.setenv("CRYPTO_SCORE_ARCHIVE_ENABLED", "false")
    get_settings.cache_clear()
    init_db()

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": _valid_llm_json_for_scan()}}]})

    service = _make_service(tmp_path, handler)
    monkeypatch.setattr(ai_research_routes, "get_ai_research_service", lambda: service)
    monkeypatch.setattr(ai_research_routes, "read_cached_top_ideas", lambda exch, tf: {"ideas": []})
    monkeypatch.setattr(ai_research_routes, "list_active_crypto_trades", lambda **kwargs: [])

    fresh_idea = TradeIdea(
        symbol="SOLUSDT",
        timeframe="4h",
        exchange="hyperliquid",
        direction="Long",
        market_regime="TRENDING_UP",
        higher_timeframe_bias="HTF_BULLISH",
        setup_grade="A+ Setup",
        setup_score=84.0,
        confidence_score=84.0,
        entry_zone=[178.4, 181.2],
        stop_loss=171.6,
        take_profit_1=196.2,
        take_profit_2=210.8,
        risk_reward_ratio=3.8,
        reason="Price defended 4H support at 178.2 and reclaimed 180.0 with expanding volume.",
        invalid_condition="4H close below 171.6",
        entry_status="READY",
        strategy_decision="TRADE",
        setup_family="trend_continuation",
        trend_alignment="with-trend",
        opportunity_key="hyperliquid|SOLUSDT|4h|LONG|trend_continuation|v1|2026-12-10T08:00:00+00:00",
    )
    fresh_analysis = SimpleNamespace(
        symbol="SOLUSDT",
        timeframe="4h",
        exchange="hyperliquid",
        current_price=180.0,
        market_regime="TRENDING_UP",
        trade_ideas=[fresh_idea],
        rejected_signals=[],
        candles=[],
    )
    monkeypatch.setattr(market_routes, "analyze_market_read_only", AsyncMock(return_value=fresh_analysis))

    client = TestClient(app)
    r_scan = client.get("/api/analyze?exchange=hyperliquid&symbol=SOLUSDT&timeframe=4h")
    assert r_scan.status_code == 200

    # Even with empty top-ideas cache and 0 Telegram-dispatched active trades, POST /api/research/signal resolves it!
    r_ai = client.post(
        "/api/research/signal",
        json={
            "source": "scan",
            "signal_id": fresh_idea.opportunity_key,
            "symbol": "SOL/USDT",
            "timeframe": "4h",
            "exchange": "hyperliquid",
        },
    )
    assert r_ai.status_code == 200
    assert r_ai.json()["symbol"] == "SOLUSDT"
    get_settings.cache_clear()




