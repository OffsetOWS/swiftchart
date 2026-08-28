from __future__ import annotations

from dataclasses import dataclass
import re

from app.trading_agent.grok import GrokContext


TRADE_DECISIONS = frozenset({"BUY", "SELL"})
MARKDOWN_LINK_PATTERN = re.compile(r"\[([^\]]+)\]\([^)]*\)")
SOURCE_MARKER_PATTERN = re.compile(r"(?:【[^】]+】|\s*\[\d+(?:\s*,\s*\d+)*\])")


def _clean_news_line(value: str) -> str:
    line = value.replace(r"\_", "_").strip().strip("`")
    line = MARKDOWN_LINK_PATTERN.sub(r"\1", line)
    line = SOURCE_MARKER_PATTERN.sub("", line)
    line = " ".join(line.split())
    return re.sub(r"\s+([.,;:!?])", r"\1", line)


def _decision(value: str | None) -> str:
    normalized = str(value or "NO_TRADE").upper().replace(" ", "_")
    return {"LONG": "BUY", "SHORT": "SELL"}.get(normalized, normalized).replace("_", " ")


@dataclass(frozen=True)
class MarketContextAssessment:
    technical_decision: str
    technical_confidence: float | None
    alignment: str
    event_risk: str
    event_minutes: int | None
    abnormal_volatility: bool
    confidence_modifier: float
    presentation_confidence: float | None
    entry_blocked: bool
    final_presentation: str
    summary: str


def assess_market_context(
    *,
    technical_decision: str | None,
    technical_confidence: float | None,
    context: GrokContext | None,
) -> MarketContextAssessment:
    decision = _decision(technical_decision)
    if context is None:
        return MarketContextAssessment(
            decision, technical_confidence, "NEUTRAL", "NONE", None, False,
            0.0, technical_confidence, False, decision, "No current macro/news modifier was applied.",
        )
    alignment = context.alignment.upper()
    modifier = 3.0 if alignment == "SUPPORTIVE" else -5.0 if alignment == "CONFLICTING" else 0.0
    if context.abnormal_volatility:
        modifier -= 5.0
    high_event_gate = context.event_risk.upper() == "HIGH" and (
        context.event_minutes is None or 0 <= context.event_minutes <= 60
    )
    modifier = max(-10.0, min(3.0, modifier - (5.0 if high_event_gate else 0.0)))
    presentation_confidence = (
        max(0.0, min(100.0, float(technical_confidence) + modifier))
        if technical_confidence is not None
        else None
    )
    blocked = decision in TRADE_DECISIONS and high_event_gate
    final = "WAIT" if blocked else decision
    if blocked:
        summary = "Valid technical setup, but entry is temporarily blocked until post-event revalidation."
    elif alignment == "CONFLICTING":
        summary = "Macro/news context conflicts with the setup; technical confidence is reduced."
    elif alignment == "SUPPORTIVE":
        summary = "Macro/news context supports the setup; confidence receives only a small increase."
    else:
        summary = "Macro/news context is neutral and does not change the technical presentation."
    return MarketContextAssessment(
        decision,
        technical_confidence,
        alignment,
        context.event_risk.upper(),
        context.event_minutes,
        context.abnormal_volatility,
        modifier,
        presentation_confidence,
        blocked,
        final,
        summary,
    )


def render_market_context(reply: str, assessment: MarketContextAssessment, context: GrokContext) -> str:
    lines = reply.splitlines()
    if lines and assessment.final_presentation != assessment.technical_decision:
        symbol = lines[0].split(" — ", 1)[0]
        lines[0] = f"{symbol} — {assessment.final_presentation}"
    news: list[str] = []
    if context.text:
        for raw_line in context.text.splitlines():
            line = _clean_news_line(raw_line)
            if line and not line.upper().startswith("CONTEXT_META"):
                news.append(line[:240])
                break
    if assessment.event_risk == "HIGH":
        timing = f" in {assessment.event_minutes} minutes" if assessment.event_minutes is not None else ""
        news.append(f"High-impact event risk{timing}; any valid entry is temporarily gated.")
    if not news:
        return "\n".join(lines)
    return "\n".join([*lines, "", "News:", *news[:2]])
