"""Strict response schema and quantitative evidence grounding validator.

Rejects fabricated prices, contradictory trade directions, exaggerated claims,
internal engineering jargon, invalid word/paragraph structure, or leaked
credentials so the LLM can NEVER alter or invent quantitative facts.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from pydantic import ValidationError

from app.services.ai_research.schemas import ResearchInsight

_PROHIBITED_PHRASES = (
    "guaranteed",
    "100% certain",
    "risk-free",
    "risk free",
    "cannot lose",
    "sure thing",
    "free money",
    "sk-or-v1-",
    "bearer ",
    "openrouter_api_key",
)

_INTERNAL_JARGON = (
    "quantitative_evidence",
    "strategy_decision",
    "entry_quality_status",
    "v2_decision_reason",
    "signal_fingerprint",
    "opportunity_key",
    "trade_allowed",
    "wait_for_retest",
    "htf_bullish",
    "htf_bearish",
    "range_bound",
    "trending_up",
    "trending_down",
    "schema_version",
)

_HEADING_PREFIX_RE = re.compile(
    r"^\s*(?:#{1,4}\s+|\*\*[^*]{2,40}:\*\*\s*|(?:market outlook|trade thesis|entry rationale|stop[- ]loss rationale|profit target|supporting confirmations|risk assessment|trade invalidation|analyst summary|paragraph\s*\d+)\s*:\s*)",
    re.IGNORECASE,
)

_LEVEL_PATTERNS = (
    ("stop", re.compile(r"\b(?:stop[- ]loss|stop|sl)\s*(?:is|at|of|placed at|set at|sits at|anchored at)?\s*\$?([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", re.IGNORECASE)),
    ("tp1", re.compile(r"\btp\s*1\s*(?:is|at|of|target|targets|sits at)?\s*\$?([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", re.IGNORECASE)),
    ("tp2", re.compile(r"\btp\s*2\s*(?:is|at|of|target|targets|sits at)?\s*\$?([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", re.IGNORECASE)),
)

MIN_INSIGHT_WORDS = 100
MAX_INSIGHT_WORDS = 300


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("Empty LLM response.")
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON object found in LLM response.")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Top-level LLM JSON must be an object.")
    return parsed


def _collect_verified_numbers(obj: Any, out: set[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        val = float(obj)
        if math.isfinite(val) and val > 0:
            out.add(val)
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_verified_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect_verified_numbers(v, out)
    elif isinstance(obj, str):
        for m in re.findall(r"(?<![A-Za-z0-9_])([0-9]+(?:\.[0-9]+)?)", obj):
            try:
                val = float(m)
                if math.isfinite(val) and val > 0:
                    out.add(val)
            except ValueError:
                pass


def _matches_verified(value: float, verified: set[float], *, rel_tol: float = 0.01) -> bool:
    for ref in verified:
        if math.isclose(value, ref, rel_tol=rel_tol, abs_tol=1e-4):
            return True
    return False


def _validate_direction_consistency(text: str, direction: str) -> list[str]:
    issues: list[str] = []
    lower = text.lower()
    if direction == "Long":
        if re.search(r"\b(?:short\s+(?:entry|setup|position|signal|trade)|enter\s+short|sell\s+short)\b", lower):
            issues.append("Report contradicts quantitative LONG direction by recommending a short trade.")
    else:
        if re.search(r"\b(?:long\s+(?:entry|setup|position|signal|trade)|enter\s+long|buy\s+long)\b", lower):
            issues.append("Report contradicts quantitative SHORT direction by recommending a long trade.")
    return issues


def _clean_paragraphs(payload: dict[str, Any]) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    raw_paragraphs = payload.get("paragraphs")
    if isinstance(raw_paragraphs, str):
        raw_paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", raw_paragraphs) if p.strip()]
    elif not isinstance(raw_paragraphs, list) and isinstance(payload.get("narrative"), str):
        raw_paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", payload["narrative"]) if p.strip()]

    if not isinstance(raw_paragraphs, list):
        return [], ["Missing 'paragraphs' list in LLM JSON payload."]

    cleaned: list[str] = []
    for raw in raw_paragraphs:
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not text:
            continue
        if _HEADING_PREFIX_RE.match(text):
            issues.append("Paragraph contains prohibited subheading or label prefix.")
            text = _HEADING_PREFIX_RE.sub("", text).strip()
        if text.startswith(("- ", "• ", "* ")):
            issues.append("Paragraph uses bullet formatting instead of cohesive prose.")
        cleaned.append(text)

    if not (3 <= len(cleaned) <= 4):
        issues.append(f"Expected 3 to 4 concise paragraphs, got {len(cleaned)}.")

    return cleaned, issues


def validate_llm_research(raw_text: str, evidence_bundle: dict[str, Any]) -> tuple[ResearchInsight | None, list[str]]:
    """Parse, schema-validate, and ground-check a cohesive AI Research Insight JSON output."""
    try:
        payload = _extract_json_object(raw_text)
    except Exception as exc:
        return None, [f"Invalid JSON payload: {exc}"]

    paragraphs, issues = _clean_paragraphs(payload)
    if not paragraphs:
        return None, issues or ["Empty narrative paragraphs."]

    narrative = "\n\n".join(paragraphs)
    word_count = len(re.findall(r"\b[\w$.%-]+\b", narrative))
    if word_count < MIN_INSIGHT_WORDS or word_count > MAX_INSIGHT_WORDS:
        issues.append(
            f"Narrative word count ({word_count}) outside acceptable cohesive bounds ({MIN_INSIGHT_WORDS}–{MAX_INSIGHT_WORDS} words)."
        )

    lower = narrative.lower()
    for phrase in _PROHIBITED_PHRASES:
        if phrase in lower:
            issues.append(f"Prohibited or unsafe phrase detected: '{phrase}'.")

    for term in _INTERNAL_JARGON:
        if term in lower:
            issues.append(f"Internal engineering terminology detected: '{term}'.")

    trade = evidence_bundle.get("quantitative_trade") or {}
    direction = str(trade.get("direction") or "Long")
    issues.extend(_validate_direction_consistency(narrative, direction))

    # Enforce TP1/TP2 execution methodology fidelity per signal.
    target_exec = evidence_bundle.get("target_execution") or {}
    exec_mode = str(target_exec.get("execution_mode") or "")
    if exec_mode == "single_target_full_exit":
        # Strip explicit negations like "without a separate runner" or "no two-stage scaling" before checking.
        positive_only = re.sub(
            r"\b(?:no|without|not|rather\s+than)\s+(?:a\s+|an\s+|any\s+)?(?:separate\s+)?(?:50%|two-stage|partial\s+scale(?:-out)?|runner(?:\s+leg)?)\b",
            "",
            lower,
        )
        if re.search(r"\b(?:50%|two-stage|partial\s+scale|runner)\b", positive_only):
            issues.append("Narrative claims two-stage 50/50 scaling on a single-target (100% exit) setup.")
    breakeven_positive = re.sub(
        r"\b(?:not|never|no|without)\s+(?:automatically\s+)?(?:moves?\s+to\s+breakeven|move\s+the\s+stop\s+to\s+breakeven)\b",
        "",
        lower,
    )
    if re.search(r"\b(?:automatically\s+moves?\s+to\s+breakeven|stop\s+moves?\s+to\s+breakeven\s+automatically)\b", breakeven_positive):
        issues.append("Narrative falsely claims automatic stop-to-breakeven shift not enabled in default tracking.")

    # Build verified numeric catalog from quantitative + on-chain evidence so cited levels cannot be fabricated.
    verified_numbers: set[float] = set()
    _collect_verified_numbers(evidence_bundle, verified_numbers)

    # Check explicitly cited stop / TP1 / TP2 levels in prose.
    level_targets = {
        "stop": {trade["stop_loss"]} if trade.get("stop_loss") else set(),
        "tp1": {trade["take_profit_1"]} if trade.get("take_profit_1") else set(),
        "tp2": {trade["take_profit_2"]} if trade.get("take_profit_2") else set(),
    }
    for kind, pattern in _LEVEL_PATTERNS:
        expected_floats = {float(v) for v in level_targets[kind] if v is not None}
        for match in pattern.finditer(narrative):
            raw_num = match.group(1).replace(",", "")
            try:
                cited = float(raw_num)
            except ValueError:
                continue
            if cited <= 0:
                continue
            if expected_floats and not _matches_verified(cited, expected_floats | verified_numbers):
                issues.append(f"Unverified {kind} price '{raw_num}' not present in quantitative evidence.")

    # Reject fabricated dollar figures anywhere in the narrative that do not exist in verified evidence.
    scaled_verified = set(verified_numbers)
    for v in list(verified_numbers):
        if v >= 1e9:
            scaled_verified.add(round(v / 1e9, 2))
        if v >= 1e6:
            scaled_verified.add(round(v / 1e6, 2))
        if v >= 1e3:
            scaled_verified.add(round(v / 1e3, 1))
    for dollar_match in re.finditer(r"\$([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*([KMBkmb])?", narrative):
        raw_val = dollar_match.group(1).replace(",", "")
        suffix = (dollar_match.group(2) or "").upper()
        try:
            val = float(raw_val)
        except ValueError:
            continue
        mult = {"K": 1e3, "M": 1e6, "B": 1e9}.get(suffix, 1.0)
        expanded = val * mult
        if not (_matches_verified(expanded, verified_numbers, rel_tol=0.02) or _matches_verified(val, scaled_verified, rel_tol=0.02)):
            issues.append(f"Fabricated dollar figure '${dollar_match.group(1)}{suffix}' not backed by verified evidence.")

    # Reject fabricated historical percentage or R-multiple claims and calibrated-probability framing.
    hist_ctx = evidence_bundle.get("historical_performance_context")
    if isinstance(hist_ctx, dict):
        if re.search(r"\b(?:probability\s+of\s+(?:winning|success|profit)|calibrated\s+probability|chance\s+of\s+(?:winning|success))\b", lower):
            issues.append("Narrative presents historical frequencies as calibrated future probabilities.")
        rec_a1 = hist_ctx.get("recorded_production_a1") or {}
        rec_summary = rec_a1.get("summary") or {}
        hist_insufficient = rec_summary.get("status") == "INSUFFICIENT_EVIDENCE"
        # Check every cited percentage (excluding standard 50% TP1/TP2 scale-out mentions)
        for pct_match in re.finditer(r"([0-9]+(?:\.[0-9]+)?)\s*%", narrative):
            try:
                pct_val = float(pct_match.group(1))
            except ValueError:
                continue
            if math.isclose(pct_val, 50.0, abs_tol=1e-6) or math.isclose(pct_val, 100.0, abs_tol=1e-6):
                continue
            if hist_insufficient and not _matches_verified(pct_val, verified_numbers, rel_tol=0.01):
                issues.append(f"Narrative cites percentage '{pct_match.group(0)}' despite INSUFFICIENT_EVIDENCE.")
            elif not _matches_verified(pct_val, verified_numbers, rel_tol=0.01):
                issues.append(f"Unverified percentage '{pct_match.group(0)}' not backed by structured evidence.")
        # Check every cited signed/unsigned R-multiple in prose against verified evidence numbers.
        for r_match in re.finditer(r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*R\b", narrative):
            try:
                r_val = abs(float(r_match.group(1)))
            except ValueError:
                continue
            if r_val <= 0:
                continue
            if not _matches_verified(r_val, verified_numbers, rel_tol=0.02):
                issues.append(f"Unverified R-multiple '{r_match.group(0)}' not backed by structured evidence.")

    if issues:
        return None, issues

    try:
        report = ResearchInsight(
            title="AI Research Insight",
            paragraphs=paragraphs,
            narrative=narrative,
            word_count=word_count,
        )
    except ValidationError as exc:
        return None, [f"Schema validation failed: {exc.errors()[0].get('msg', 'invalid schema')}"]

    return report, []
