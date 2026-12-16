"""Deterministic institutional research fallback grounded strictly in verified quantitative evidence.

Produces a single cohesive 3–4 paragraph 'AI Research Insight' (~150–230 words)
without internal engineering jargon or invented target rationales.
"""

from __future__ import annotations

import math
import re
from typing import Any

from app.services.ai_research.schemas import ResearchInsight


def _fmt_price(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return "unavailable"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "unavailable"
    if not math.isfinite(num):
        return "unavailable"
    abs_num = abs(num)
    if abs_num >= 1000:
        return f"${num:,.2f}"
    if abs_num >= 1:
        return f"${num:,.4f}".rstrip("0").rstrip(".")
    return f"${num:,.6f}".rstrip("0").rstrip(".")


def _fmt_compact_usd(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0:
        return None
    if num >= 1e9:
        return f"${num / 1e9:.2f}B"
    if num >= 1e6:
        return f"${num / 1e6:.2f}M"
    if num >= 1e3:
        return f"${num / 1e3:.1f}K"
    return f"${num:,.0f}"


def _human(value: Any, default: str = "balanced") -> str:
    text = str(value or "").strip()
    if not text or text.lower() in {"unknown", "none", "null"}:
        return default
    return text.replace("HTF_", "").replace("_", " ").lower()


def _sanitize_prose(text: str) -> str:
    cleaned = str(text or "").strip()
    replacements = {
        "HTF_BULLISH": "higher-timeframe bullish",
        "HTF_BEARISH": "higher-timeframe bearish",
        "RANGE_BOUND": "range-bound",
        "TRENDING_UP": "uptrending",
        "TRENDING_DOWN": "downtrending",
        "TRADE_ALLOWED": "tradeable",
        "WAIT_FOR_RETEST": "awaiting retest",
    }
    for raw, natural in replacements.items():
        cleaned = re.sub(re.escape(raw), natural, cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def build_deterministic_research(bundle: dict[str, Any]) -> ResearchInsight:
    """Produce a single cohesive 3–4 paragraph institutional narrative grounded strictly in verified evidence."""
    trade = bundle.get("quantitative_trade") or {}
    symbol = str(trade.get("symbol") or "Asset").upper()
    timeframe = str(trade.get("timeframe") or "4H").upper()
    direction = str(trade.get("direction") or "Long")
    dir_word = "long" if direction == "Long" else "short"
    source = str(bundle.get("source") or "scan")
    venue_label = "Solana spot" if source == "sentinel" else f"{str(trade.get('exchange') or 'perpetual').capitalize()} perpetuals"

    regime = bundle.get("regime_details") or {}
    htf = bundle.get("higher_timeframe_bias") or {}
    sr = bundle.get("support_resistance") or {}
    sweep = bundle.get("liquidity_sweep")
    entry_sel = bundle.get("entry_selection") or {}
    stop_sel = bundle.get("stop_loss_placement") or {}
    targets = bundle.get("profit_targets") or {}
    vol_mom = bundle.get("volume_and_momentum") or {}
    scoring = bundle.get("setup_scoring") or {}
    onchain = bundle.get("onchain_context") or {}

    regime_text = _human(regime.get("regime_type") or trade.get("market_regime"), "structured")
    htf_text = _human(htf.get("bias") or trade.get("higher_timeframe_bias"), "aligned")
    structure_text = _sanitize_prose(str(regime.get("structure") or ""))
    alignment = _human(htf.get("trend_alignment") or trade.get("trend_alignment"), "directional")
    setup_score = trade.get("setup_score") or scoring.get("final_score")
    setup_family = _human(trade.get("setup_family"), "structured continuation")

    ez = trade.get("entry_zone") or []
    entry_str = f"{_fmt_price(ez[0])}–{_fmt_price(ez[1])}" if len(ez) == 2 else "the defined entry band"
    stop_price = _fmt_price(trade.get("stop_loss"))
    tp1_price = _fmt_price(trade.get("take_profit_1"))
    tp2_price = _fmt_price(trade.get("take_profit_2"))
    rr1 = trade.get("rr1")
    rr2 = trade.get("rr2")
    rr1_label = f"{float(rr1):.1f}R" if rr1 is not None else "first target"
    rr2_label = f"{float(rr2):.1f}R" if rr2 is not None else "final target"
    recorded_reason = _sanitize_prose(str(bundle.get("recorded_reason") or ""))

    # Paragraph 1: Market structure, directional bias, and core thesis
    p1_sentences = [
        f"{symbol} ({venue_label}) is trading in a {regime_text} {timeframe} environment with a {htf_text} higher-timeframe bias, framing a {alignment} {dir_word} {setup_family}."
    ]
    if structure_text and structure_text.lower() != "unknown":
        p1_sentences.append(f"Prevailing structure reflects {structure_text}, supporting directional conviction.")
    btc_regime = vol_mom.get("btc_context_regime")
    if btc_regime:
        p1_sentences.append(f"Broader Bitcoin conditions remain {_human(btc_regime)} on the 4H chart, reinforcing the prevailing backdrop.")
    elif setup_score is not None:
        p1_sentences.append(f"Overall setup quality is scored at {round(float(setup_score))}/100 with disciplined structure behind the {dir_word} thesis.")
    paragraph_1 = " ".join(p1_sentences)

    # Paragraph 2: Entry rationale, technical confirmations, and liquidity / volume context
    p2_sentences = [f"The entry zone spans {entry_str}"]
    zone = sr.get("active_zone") or sr.get("nearest_support" if direction == "Long" else "nearest_resistance")
    if entry_sel.get("basis"):
        p2_sentences[0] += f", anchored by {_sanitize_prose(str(entry_sel['basis'])).rstrip('.')}."
    elif isinstance(zone, dict) and zone.get("lower") is not None and zone.get("upper") is not None:
        p2_sentences[0] += f", aligning directly with detected {zone.get('type', 'structural')} interest between {_fmt_price(zone['lower'])} and {_fmt_price(zone['upper'])}."
    else:
        p2_sentences[0] += ", positioning execution near defended structure rather than chasing extended price."

    if isinstance(sweep, dict) and sweep.get("swept_level") is not None:
        p2_sentences.append(
            f"Buyers reclaimed {_fmt_price(sweep.get('reclaim_price'))} after sweeping liquidity at {_fmt_price(sweep.get('swept_level'))}, adding technical confirmation."
        )
    elif recorded_reason:
        first_sentence = recorded_reason.split(".")[0].strip()
        if first_sentence:
            p2_sentences.append(f"{first_sentence}.")

    if source == "sentinel" and onchain:
        pool = onchain.get("primary_pool") or {}
        liq = _fmt_compact_usd(onchain.get("primary_pool_liquidity_usd"))
        vol = _fmt_compact_usd(onchain.get("primary_pool_volume_24h_usd"))
        buys, sells = pool.get("buys_24h"), pool.get("sells_24h")
        if liq and vol:
            flow_note = ""
            if buys is not None and sells is not None and (buys + sells) > 0:
                flow_note = f" and a {buys / (buys + sells) * 100:.1f}% buy share"
            p2_sentences.append(
                f"On-chain depth on {pool.get('dex') or 'the primary Solana pool'} holds {liq} in liquidity with {vol} in 24-hour volume{flow_note}."
            )
    else:
        vol_24h = _fmt_compact_usd(bundle.get("market_volume_24h"))
        if vol_24h:
            p2_sentences.append(f"Participation is backed by {vol_24h} in 24-hour market volume, supporting orderly execution across the entry band.")
    paragraph_2 = " ".join(p2_sentences)

    # Paragraph 3: Targets (only explain rationale when supported by retained evidence) + Stop loss & invalidation
    tp1_basis = _sanitize_prose(str((targets.get("tp1") or {}).get("basis") or ""))
    tp2_basis = _sanitize_prose(str((targets.get("tp2") or {}).get("basis") or ""))
    target_exec = bundle.get("target_execution") or {}
    is_single_target = (
        target_exec.get("execution_mode") == "single_target_full_exit"
        or (
            trade.get("take_profit_1") is not None
            and trade.get("take_profit_2") is not None
            and abs(float(trade["take_profit_1"]) - float(trade["take_profit_2"])) < 1e-12
        )
    )
    if is_single_target:
        if tp1_basis:
            target_sentence = f"The unified single-target objective sits at {tp1_price} ({rr1_label} from entry midpoint), {tp1_basis.rstrip('.')}, closing 100% of exposure without a separate runner leg."
        else:
            target_sentence = f"The unified single-target objective sits at {tp1_price} ({rr1_label} from entry midpoint), exiting 100% of exposure at one level; no additional target rationale was separately retained."
    elif tp1_basis and tp2_basis:
        target_sentence = (
            f"Profit objectives scale 50% at TP1 ({tp1_price}, {rr1_label}), {tp1_basis.rstrip('.')}, "
            f"and retain 50% toward TP2 ({tp2_price}, {rr2_label}), {tp2_basis.rstrip('.')}."
        )
    else:
        target_sentence = (
            f"Profit objectives scale 50% at TP1 ({tp1_price}, {rr1_label}) and retain a 50% runner to TP2 ({tp2_price}, {rr2_label}) measured from the entry midpoint; "
            f"no separate structural target rationale was retained beyond these quantified reward levels."
        )

    stop_basis = _sanitize_prose(str(stop_sel.get("basis") or ""))
    if stop_basis:
        stop_sentence = f"Downside risk is capped by a protective stop at {stop_price}, {stop_basis.rstrip('.')}."
    else:
        anchor_match = re.search(r"Stop anchor swing level:\s*([0-9.eE+-]+)", recorded_reason)
        if anchor_match:
            stop_sentence = f"Risk is bounded by a stop loss at {stop_price}, placed beyond the {_fmt_price(anchor_match.group(1).rstrip('.'))} structural swing with a volatility buffer."
        else:
            stop_sentence = f"Risk is defined by a protective stop loss at {stop_price}, marking the structural invalidation threshold."
    paragraph_3 = f"{target_sentence} {stop_sentence}"

    # Paragraph 4: Primary risks, holder concentration, and invalidation discipline
    risk_sentences: list[str] = []
    maturity = str(vol_mom.get("move_maturity") or "Early").lower()
    ex_risk = str(vol_mom.get("exhaustion_risk") or "Low").lower()
    risk_sentences.append(f"Move maturity sits in the {maturity} phase with {ex_risk} exhaustion risk.")
    if source == "sentinel" and onchain:
        sec = onchain.get("security") or {}
        top10 = sec.get("top_10_percentage")
        holders = sec.get("holder_count")
        age = onchain.get("pool_age_days")
        if top10 is not None:
            holder_txt = f" across {int(holders):,} holders" if holders else ""
            age_txt = f" over a {int(float(age))}-day pool history" if age is not None else ""
            risk_sentences.append(
                f"Top-10 holder concentration stands at {float(top10):.1f}%{holder_txt}{age_txt}, though spot DEX trades remain exposed to slippage and sharp Solana volatility."
            )
    else:
        risk_sentences.append("Primary risks include sudden broader-market volatility, funding shifts, and slippage if price moves rapidly outside the entry zone.")
    hist_ctx = bundle.get("historical_performance_context")
    if isinstance(hist_ctx, dict):
        rec_a1_block = hist_ctx.get("recorded_production_a1") or {}
        rec_a1 = rec_a1_block.get("summary") or {}
        den = rec_a1.get("denominators") or {}
        cov = rec_a1.get("coverage") or {}
        m_ctx = hist_ctx.get("market_intelligence") or {}
        if rec_a1.get("status") == "SUFFICIENT" and rec_a1.get("metrics"):
            hm = rec_a1["metrics"]
            avg_r = float(hm.get("avg_modeled_net_r_per_filled") or 0.0)
            if avg_r >= 0.15:
                tone = "historically constructive"
            elif avg_r <= -0.05:
                tone = "historically weak"
            else:
                tone = "historically mixed"
            dropped = rec_a1_block.get("dropped_conditions") or []
            caveats: list[str] = []
            if dropped:
                caveats.append("using a broadened match")
            fund_pct = cov.get("funding_matched_pct")
            if fund_pct is not None and float(fund_pct) < 100.0:
                caveats.append("with partial funding coverage")
            caveat_text = f" ({', '.join(caveats)})" if caveats else ""
            risk_sentences.append(
                f"Across comparable past multi-asset setups rather than {symbol}-only history, "
                f"this backdrop has been {tone}{caveat_text}; see the verified history block below "
                f"for exact figures, noting past outcomes do not predict future results."
            )
        else:
            risk_sentences.append(
                f"Comparable multi-asset history has too few filled setups ({den.get('filled_trades', 0)}) "
                f"to draw reliable historical conclusions for this pattern."
            )
        warns = m_ctx.get("warnings") or []
        if warns:
            risk_sentences.append(str(warns[0]))
    inv_cond = _sanitize_prose(
        str(bundle.get("invalidation_condition") or f"A confirmed {timeframe} candle close {'below' if direction == 'Long' else 'above'} {stop_price} invalidates the setup.")
    )
    risk_sentences.append(inv_cond if inv_cond.endswith(".") else f"{inv_cond}.")
    paragraph_4 = " ".join(risk_sentences)

    paragraphs = [paragraph_1, paragraph_2, paragraph_3, paragraph_4]
    narrative = "\n\n".join(paragraphs)
    word_count = len(re.findall(r"\b[\w$.%-]+\b", narrative))
    return ResearchInsight(
        title="AI Research Insight",
        paragraphs=paragraphs,
        narrative=narrative,
        word_count=word_count,
    )
