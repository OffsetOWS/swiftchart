"""Compact, professional Discord embed builders with built-in credential redaction."""

from __future__ import annotations

from datetime import UTC, datetime
import re
from typing import Any

from swift_ai.schemas import CounterfactualOutcome, DecisionRecord, SignalInput

_SECRET_PATTERNS = [
    re.compile(r"0x[a-fA-F0-9]{64}"),
    re.compile(r"AIza[0-9A-Za-z_-]{25,}"),
    re.compile(r"sk-or-[0-9A-Za-z_-]{16,}"),
    re.compile(r"(?i)(token|secret|private[_-]?key|api[_-]?key|password)([\s:=]+)([^\s,;\"']+)"),
]

COLOR_GREEN = 0x16A34A
COLOR_RED = 0xDC2626
COLOR_AMBER = 0xD97706
COLOR_BLUE = 0x2563EB
COLOR_SLATE = 0x475569


def redact_secrets(text: str) -> str:
    cleaned = str(text or "")
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 3:
            cleaned = pat.sub(r"\1\2[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


def _clean_embed(embed: dict[str, Any], *, paper_mode: bool = True) -> dict[str, Any]:
    """Recursively redact any accidental secret patterns and label PAPER MODE vs TESTNET clearly."""
    badge = "[PAPER MODE]" if paper_mode else "[TESTNET]"
    if "title" in embed:
        title = redact_secrets(embed["title"])
        if "[PAPER MODE]" not in title and "[TESTNET]" not in title:
            title = f"{badge} {title}"
        embed["title"] = title[:256]
    if "description" in embed:
        embed["description"] = redact_secrets(embed["description"])[:2000]
    for f in embed.get("fields", []):
        f["name"] = redact_secrets(f.get("name", ""))[:256]
        f["value"] = redact_secrets(f.get("value", ""))[:1024]
    embed["footer"] = {
        "text": (
            "Swift AI • PAPER MODE (Simulated Only — No Live Orders)"
            if paper_mode
            else "Swift AI • HYPERLIQUID TESTNET (Simulated Capital Only)"
        )
    }
    embed.setdefault("timestamp", datetime.now(UTC).isoformat())
    return embed


def build_signal_embed(signal: SignalInput, *, btc_5d_aligned: bool | None) -> dict[str, Any]:
    align_str = "ALIGNED" if btc_5d_aligned is True else ("OPPOSED" if btc_5d_aligned is False else "UNKNOWN")
    return _clean_embed(
        {
            "title": f"Incoming Signal | {signal.symbol} {signal.direction} ({signal.timeframe})",
            "color": COLOR_BLUE,
            "fields": [
                {"name": "Entry Zone", "value": f"`{signal.entry_zone_low}` – `{signal.entry_zone_high}`", "inline": True},
                {"name": "Stop / TP1 / TP2", "value": f"`{signal.stop_loss}` / `{signal.take_profit_1}` / `{signal.take_profit_2}`", "inline": True},
                {"name": "Regime / BTC 5d", "value": f"{signal.market_regime or 'UNKNOWN'} | {align_str}", "inline": True},
                {"name": "Confidence", "value": f"{signal.confidence_score:.1f}", "inline": True},
                {"name": "Signal ID", "value": f"`{signal.signal_id}`", "inline": True},
            ],
        }
    )


def build_decision_embed(decision: DecisionRecord) -> dict[str, Any]:
    color_map = {"ENTER": COLOR_GREEN, "REDUCE": COLOR_AMBER, "WAIT": COLOR_BLUE, "REJECT": COLOR_RED, "ABSTAIN": COLOR_SLATE}
    hist = decision.supporting_statistics.get("historical_metrics") or {}
    denoms = decision.supporting_statistics.get("denominators") or {}
    exp = hist.get("avg_modeled_net_r_per_filled")
    pf = hist.get("profit_factor")
    n_filled = denoms.get("filled_trades", 0)
    hist_line = f"N={n_filled} | Exp={exp:+.3f}R | PF={pf}" if exp is not None else f"N={n_filled} (Insufficient)"

    fields = [
        {"name": "Verdict", "value": f"**{decision.action}** (`{decision.size_multiplier:.2f}x`)", "inline": True},
        {"name": "Evidence", "value": f"{decision.evidence_quality} | {hist_line}", "inline": True},
        {"name": "Model", "value": f"`{decision.provider}:{decision.model}`{' (MOCK)' if decision.is_mocked else ''}", "inline": True},
        {"name": "Rationale", "value": decision.rationale[:900], "inline": False},
    ]
    if decision.risk_warnings:
        fields.append({"name": "Risk Warnings", "value": "\n".join(f"- {w}" for w in decision.risk_warnings[:4]), "inline": False})
    if decision.wait_reassessment_deadline_utc:
        fields.append({"name": "WAIT Deadline (UTC)", "value": f"`{decision.wait_reassessment_deadline_utc}`", "inline": True})
    if decision.fail_closed_reason:
        fields.append({"name": "Fail-Closed", "value": f"`{decision.fail_closed_reason}`", "inline": True})

    return _clean_embed(
        {
            "title": f"AI Decision | {decision.symbol} {decision.direction} → {decision.action}",
            "color": color_map.get(decision.action, COLOR_SLATE),
            "fields": fields,
        }
    )


def build_execution_embed(symbol: str, side: str, status: str, details: dict[str, Any], *, paper_mode: bool = True) -> dict[str, Any]:
    ok = status in {"filled", "paper", "protected"}
    stage_map = {
        "pending_c2": "PENDING ENTRY",
        "submitted": "ORDER SUBMITTED",
        "filled": "PROTECTED POSITION" if details.get("stop_loss_active") else "FILLED POSITION",
        "closed": "CLOSED TRADE",
        "emergency_closed": "EMERGENCY CLOSED (UNPROTECTED)",
        "paper": "SIMULATED PAPER FILL",
    }
    stage = stage_map.get(status.lower(), status.upper())
    lev_val = float(details.get("leverage") or 1.0)
    lev_label = f"{int(round(lev_val))}x" if abs(lev_val - round(lev_val)) < 1e-6 else f"{lev_val:.2f}x"
    if details.get("leverage_verified") is True:
        lev_label += " (Verified)"
    margin_val = float(details.get("required_margin") or 0.0)
    risk_usd = float(details.get("risk_amount") or 0.0)
    risk_pct = float(details.get("risk_percent") or 0.0)
    return _clean_embed(
        {
            "title": f"{stage} | {symbol} {side}",
            "color": COLOR_GREEN if ok else COLOR_RED,
            "fields": [
                {"name": "Fill / Position Size", "value": f"`{details.get('fill_price', details.get('entry'))}` | sz=`{details.get('size', details.get('position_size'))}`", "inline": True},
                {"name": "SL / TP (3R)", "value": f"`{details.get('stop_loss')}` / `{details.get('tp_3r', details.get('take_profits'))}`", "inline": True},
                {"name": "SL Verified", "value": str(details.get("stop_loss_active", details.get("status"))), "inline": True},
                {"name": "Leverage / Margin", "value": f"`{lev_label}` | Margin `${margin_val:,.2f}`", "inline": True},
                {"name": "Expected Risk", "value": f"`${risk_usd:,.2f}` (`{risk_pct:.2f}%`)", "inline": True},
            ],
        },
        paper_mode=paper_mode,
    )


def build_open_positions_embed(positions: list[dict[str, Any]], *, balance: float, mtm_dd_pct: float, status: str) -> dict[str, Any]:
    if not positions:
        desc = "No open positions on Portfolio D (Hyperliquid Testnet)."
    else:
        lines = []
        for p in positions[:15]:
            upnl = float(p.get("unrealized_pnl") or 0.0)
            lines.append(f"• **{p.get('symbol') or p.get('coin')}** {p.get('side', '')} | sz `{p.get('size')}` @ `{p.get('entry')}` | uPnL `{upnl:+.2f}`")
        desc = "\n".join(lines)
    return _clean_embed(
        {
            "title": f"Live Open Positions (Portfolio D — Testnet) | Status: {status.upper()}",
            "description": desc,
            "color": COLOR_BLUE if status == "active" else COLOR_AMBER,
            "fields": [
                {"name": "Balance (USDC)", "value": f"`${balance:,.2f}`", "inline": True},
                {"name": "MTM Drawdown", "value": f"`{mtm_dd_pct:.2f}%`", "inline": True},
                {"name": "Open Count", "value": f"`{len(positions)}`", "inline": True},
            ],
        }
    )


def build_comparison_embed(comparison: dict[str, Any]) -> dict[str, Any]:
    lines = []
    for key in ("A", "B", "C", "D_virtual", "D_live"):
        row = comparison.get(key) or {}
        lines.append(
            f"**{key}**: trades `{row.get('total_trades', 0)}` (open `{row.get('open_trades', 0)}`) | "
            f"WR `{row.get('win_rate_pct', 0):.1f}%` | Net R `{row.get('net_r', 0):+.3f}R`"
        )
    return _clean_embed(
        {
            "title": "Strategy Comparison (A / B / C / D_virtual vs D_live Testnet)",
            "description": "\n".join(lines),
            "color": COLOR_BLUE,
        }
    )


def build_rejected_outcome_embed(decision: DecisionRecord, cf: CounterfactualOutcome) -> dict[str, Any]:
    color = COLOR_GREEN if cf.counterfactual_verdict == "AVOIDED_LOSS" else COLOR_AMBER
    return _clean_embed(
        {
            "title": f"Rejected Opportunity Resolved | {decision.symbol} ({decision.action})",
            "color": color,
            "fields": [
                {"name": "Counterfactual Verdict", "value": f"**{cf.counterfactual_verdict}**", "inline": True},
                {"name": "Hypothetical Net R", "value": f"`{cf.net_r:+.3f}R`" if cf.net_r is not None else "`N/A`", "inline": True},
                {"name": "Original Rationale", "value": decision.rationale[:400], "inline": False},
            ],
        }
    )


def build_risk_alert_embed(title: str, message: str, *, paper_mode: bool = True) -> dict[str, Any]:
    return _clean_embed({"title": f"Risk Alert | {title}", "description": message, "color": COLOR_RED}, paper_mode=paper_mode)
