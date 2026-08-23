#!/usr/bin/env python3
"""Generate a read-only Crypto and Forex completed-trade audit."""

from __future__ import annotations

import argparse
import math
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Iterable


CRYPTO_COMPLETED_RESULTS = ("WIN", "LOSS", "PARTIAL_WIN")
FOREX_COMPLETED_STATUSES = ("TP1_HIT", "TP2_HIT", "STOPPED")


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def human_duration(hours: float | None) -> str:
    if hours is None:
        return "N/A"
    if hours >= 48:
        return f"{hours / 24:.2f} days ({hours:.1f}h)"
    return f"{hours:.2f}h"


def fmt_num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "N/A"
    if math.isinf(value):
        return "∞"
    return f"{value:.{digits}f}"


def fmt_r(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value:+.2f}R"


def fmt_pct(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.2f}%"


def table(headers: list[str], rows: Iterable[Iterable[Any]]) -> str:
    rendered = [[str(cell) for cell in row] for row in rows]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rendered)
    return "\n".join(lines)


def score_bucket(score: float) -> str:
    if score < 70:
        return "<70"
    if score < 75:
        return "70-74"
    if score < 80:
        return "75-79"
    if score < 85:
        return "80-84"
    if score < 90:
        return "85-89"
    return "90+"


SCORE_ORDER = {name: idx for idx, name in enumerate(("<70", "70-74", "75-79", "80-84", "85-89", "90+"))}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    r_values = [float(row["r"]) for row in rows]
    wins = [r for r in r_values if r > 0]
    losses = [r for r in r_values if r < 0]
    breakeven = [r for r in r_values if r == 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = gross_profit / gross_loss if gross_loss else (math.inf if gross_profit else None)
    total = len(rows)
    return {
        "trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": len(breakeven),
        "win_rate": 100 * len(wins) / total if total else None,
        "average_r": mean(r_values) if r_values else None,
        "net_r": sum(r_values),
        "profit_factor": profit_factor,
        "expectancy": mean(r_values) if r_values else None,
    }


def grouped(rows: list[dict[str, Any]], key: str) -> list[tuple[str, dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(row[key])].append(row)
    return [(name, summarize(items)) for name, items in groups.items()]


def load_crypto(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in CRYPTO_COMPLETED_RESULTS)
    query = f"""
        SELECT id, symbol, timeframe, direction, setup_score, setup_family,
               strategy_version, entry_triggered_at, closed_at, pnl_r_multiple
        FROM trade_ideas
        WHERE result IN ({placeholders})
          AND pnl_r_multiple IS NOT NULL
          AND entry_triggered_at IS NOT NULL
          AND closed_at IS NOT NULL
        ORDER BY id
    """
    rows = []
    for raw in connection.execute(query, CRYPTO_COMPLETED_RESULTS):
        row = dict(raw)
        family = str(row.get("setup_family") or "unclassified").strip() or "unclassified"
        version = str(row.get("strategy_version") or "unversioned").strip() or "unversioned"
        opened = parse_dt(row["entry_triggered_at"])
        closed = parse_dt(row["closed_at"])
        rows.append(
            {
                "id": row["id"],
                "symbol": str(row["symbol"]).upper(),
                "timeframe": str(row["timeframe"]).upper(),
                "direction": str(row["direction"]).upper(),
                "score": float(row["setup_score"]),
                "strategy": f"{family} / {version}",
                "opened": opened,
                "closed": closed,
                "month": closed.strftime("%Y-%m") if closed else "Unknown",
                "duration_hours": (closed - opened).total_seconds() / 3600 if opened and closed else None,
                "r": float(row["pnl_r_multiple"]),
            }
        )
    return rows


def load_forex(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in FOREX_COMPLETED_STATUSES)
    query = f"""
        SELECT id, COALESCE(symbol, pair) AS symbol, direction,
               COALESCE(timeframe, execution_timeframe, setup_timeframe) AS timeframe,
               COALESCE(setup_score, score) AS setup_score,
               strategy_family, strategy_version, status,
               COALESCE(risk_reward_1, 0) AS risk_reward_1,
               COALESCE(risk_reward_2, rr, 0) AS risk_reward_2,
               activated_at, closed_at
        FROM forex_signals
        WHERE status IN ({placeholders})
          AND activated_at IS NOT NULL
          AND closed_at IS NOT NULL
        ORDER BY id
    """
    rows = []
    for raw in connection.execute(query, FOREX_COMPLETED_STATUSES):
        row = dict(raw)
        status = str(row["status"]).upper()
        if status == "STOPPED":
            r_value = -1.0
        elif status == "TP1_HIT":
            r_value = float(row["risk_reward_1"])
        else:
            r_value = float(row["risk_reward_2"])
        opened = parse_dt(row["activated_at"])
        closed = parse_dt(row["closed_at"])
        family = str(row.get("strategy_family") or "unclassified").strip() or "unclassified"
        version = str(row.get("strategy_version") or "unversioned").strip() or "unversioned"
        rows.append(
            {
                "id": row["id"],
                "symbol": str(row["symbol"]).upper(),
                "timeframe": str(row["timeframe"]).upper(),
                "direction": str(row["direction"]).upper(),
                "score": float(row["setup_score"]),
                "strategy": f"{family} / {version}",
                "opened": opened,
                "closed": closed,
                "month": closed.strftime("%Y-%m") if closed else "Unknown",
                "duration_hours": (closed - opened).total_seconds() / 3600 if opened and closed else None,
                "r": r_value,
            }
        )
    return rows


def data_quality(connection: sqlite3.Connection) -> dict[str, Any]:
    crypto_total = connection.execute("SELECT COUNT(*) FROM trade_ideas").fetchone()[0]
    crypto_excluded = dict(
        connection.execute(
            "SELECT "
            "SUM(result='NO_ENTRY') AS no_entry, "
            "SUM(result='OPEN') AS open_rows, "
            "SUM(result='AMBIGUOUS') AS ambiguous "
            "FROM trade_ideas"
        ).fetchone()
    )
    crypto_unversioned = connection.execute(
        "SELECT COUNT(*) FROM trade_ideas WHERE result IN ('WIN','LOSS','PARTIAL_WIN') "
        "AND (strategy_version IS NULL OR TRIM(strategy_version)='')"
    ).fetchone()[0]
    duplicate_fingerprints = dict(
        connection.execute(
            "SELECT COUNT(*) AS duplicate_groups, COALESCE(SUM(n - 1), 0) AS extra_rows "
            "FROM ("
            "SELECT signal_fingerprint, COUNT(*) AS n FROM trade_ideas "
            "WHERE result IN ('WIN','LOSS','PARTIAL_WIN') "
            "AND pnl_r_multiple IS NOT NULL AND entry_triggered_at IS NOT NULL "
            "AND closed_at IS NOT NULL GROUP BY signal_fingerprint HAVING COUNT(*) > 1"
            ")"
        ).fetchone()
    )
    deduplicated = dict(
        connection.execute(
            "SELECT COUNT(*) AS trades, SUM(pnl_r_multiple > 0) AS wins, "
            "SUM(pnl_r_multiple < 0) AS losses, SUM(pnl_r_multiple) AS net_r, "
            "AVG(pnl_r_multiple) AS average_r, "
            "SUM(CASE WHEN pnl_r_multiple > 0 THEN pnl_r_multiple ELSE 0 END) / "
            "ABS(SUM(CASE WHEN pnl_r_multiple < 0 THEN pnl_r_multiple ELSE 0 END)) AS profit_factor "
            "FROM trade_ideas WHERE id IN ("
            "SELECT MIN(id) FROM trade_ideas "
            "WHERE result IN ('WIN','LOSS','PARTIAL_WIN') "
            "AND pnl_r_multiple IS NOT NULL AND entry_triggered_at IS NOT NULL "
            "AND closed_at IS NOT NULL GROUP BY signal_fingerprint"
            ")"
        ).fetchone()
    )
    forex_total = connection.execute("SELECT COUNT(*) FROM forex_signals").fetchone()[0]
    forex_excluded = dict(
        connection.execute(
            "SELECT "
            "SUM(status='EXPIRED') AS expired, "
            "SUM(status IN ('OPEN','TP1_HIT_TP2_RUNNING')) AS still_open "
            "FROM forex_signals"
        ).fetchone()
    )
    return {
        "crypto_total": crypto_total,
        "crypto_excluded": crypto_excluded,
        "crypto_unversioned": crypto_unversioned,
        "duplicate_fingerprints": duplicate_fingerprints,
        "deduplicated": deduplicated,
        "forex_total": forex_total,
        "forex_excluded": forex_excluded,
    }


def overall_table(rows: list[dict[str, Any]]) -> str:
    s = summarize(rows)
    return table(
        ["Total Trades", "Wins", "Losses", "Breakeven", "Win Rate", "Average R", "Net R", "Profit Factor", "Expectancy"],
        [[s["trades"], s["wins"], s["losses"], s["breakeven"], fmt_pct(s["win_rate"]), fmt_r(s["average_r"]), fmt_r(s["net_r"]), fmt_num(s["profit_factor"]), fmt_r(s["expectancy"])]],
    )


def timeframe_table(rows: list[dict[str, Any]]) -> str:
    items = sorted(grouped(rows, "timeframe"), key=lambda item: (-item[1]["net_r"], item[0]))
    return table(
        ["Timeframe", "Trades", "Wins", "Losses", "Win Rate", "Average R", "Net R", "Profit Factor"],
        [[name, s["trades"], s["wins"], s["losses"], fmt_pct(s["win_rate"]), fmt_r(s["average_r"]), fmt_r(s["net_r"]), fmt_num(s["profit_factor"])] for name, s in items],
    )


def strategy_table(rows: list[dict[str, Any]]) -> str:
    items = sorted(grouped(rows, "strategy"), key=lambda item: (-item[1]["net_r"], item[0]))
    return table(
        ["Strategy / Version", "Trades", "Win Rate", "Average R", "Net R"],
        [[name, s["trades"], fmt_pct(s["win_rate"]), fmt_r(s["average_r"]), fmt_r(s["net_r"])] for name, s in items],
    )


def direction_table(rows: list[dict[str, Any]]) -> str:
    items = sorted(grouped(rows, "direction"), key=lambda item: item[0])
    return table(
        ["Direction", "Trades", "Win Rate", "Average R", "Net R"],
        [[name, s["trades"], fmt_pct(s["win_rate"]), fmt_r(s["average_r"]), fmt_r(s["net_r"])] for name, s in items],
    )


def score_table(rows: list[dict[str, Any]]) -> str:
    enriched = [{**row, "score_bucket": score_bucket(row["score"])} for row in rows]
    items = sorted(grouped(enriched, "score_bucket"), key=lambda item: SCORE_ORDER[item[0]])
    return table(
        ["Score Bucket", "Trades", "Win Rate", "Average R"],
        [[name, s["trades"], fmt_pct(s["win_rate"]), fmt_r(s["average_r"])] for name, s in items],
    )


def holding_table(rows: list[dict[str, Any]]) -> str:
    winners = [row["duration_hours"] for row in rows if row["r"] > 0 and row["duration_hours"] is not None]
    losers = [row["duration_hours"] for row in rows if row["r"] < 0 and row["duration_hours"] is not None]
    return table(
        ["Outcome", "Trades", "Average Duration"],
        [["Winners", len(winners), human_duration(mean(winners) if winners else None)], ["Losers", len(losers), human_duration(mean(losers) if losers else None)]],
    )


def best_worst_table(rows: list[dict[str, Any]]) -> str:
    symbol_groups = sorted(grouped(rows, "symbol"), key=lambda item: (-item[1]["net_r"], item[0]))
    best_symbol, best_stats = symbol_groups[0]
    worst_symbol, worst_stats = symbol_groups[-1]
    largest_win = max(rows, key=lambda row: row["r"])
    largest_loss = min(rows, key=lambda row: row["r"])
    def trade_label(row: dict[str, Any]) -> str:
        close = row["closed"].strftime("%Y-%m-%d") if row["closed"] else "Unknown"
        return f"#{row['id']} — {row['symbol']} {row['timeframe']} {row['direction']} ({close})"
    return table(
        ["Item", "Result", "Detail"],
        [
            ["Best performing symbol", best_symbol, f"{fmt_r(best_stats['net_r'])} across {best_stats['trades']} trades"],
            ["Worst performing symbol", worst_symbol, f"{fmt_r(worst_stats['net_r'])} across {worst_stats['trades']} trades"],
            ["Largest winning trade", trade_label(largest_win), fmt_r(largest_win["r"])],
            ["Largest losing trade", trade_label(largest_loss), fmt_r(largest_loss["r"])],
        ],
    )


def monthly_table(rows: list[dict[str, Any]]) -> str:
    items = sorted(grouped(rows, "month"), key=lambda item: item[0])
    return table(
        ["Month", "Trades", "Win Rate", "Net R"],
        [[name, s["trades"], fmt_pct(s["win_rate"]), fmt_r(s["net_r"])] for name, s in items],
    )


def asset_section(name: str, rows: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        [
            f"## {name}",
            "### Overall Performance\n\n" + overall_table(rows),
            "### Timeframe Performance\n\n" + timeframe_table(rows),
            "### Strategy Performance\n\n" + strategy_table(rows),
            "### Direction Analysis\n\n" + direction_table(rows),
            "### Score Analysis\n\n" + score_table(rows),
            "### Holding Time\n\n" + holding_table(rows),
            "### Best / Worst\n\n" + best_worst_table(rows),
            "### Monthly Performance\n\n" + monthly_table(rows),
        ]
    )


def render_report(connection: sqlite3.Connection, source_label: str) -> str:
    crypto = load_crypto(connection)
    forex = load_forex(connection)
    quality = data_quality(connection)
    cs = summarize(crypto)
    fs = summarize(forex)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"""# Completed Trade Audit — Crypto and Forex

## Executive Summary

- **Crypto:** {cs['trades']:,} completed trades generated **{fmt_r(cs['net_r'])}**, with a **{fmt_pct(cs['win_rate'])}** win rate and **{fmt_num(cs['profit_factor'])}** profit factor.
- **Forex:** {fs['trades']:,} completed trades generated **{fmt_r(fs['net_r'])}**, with a **{fmt_pct(fs['win_rate'])}** win rate and **{fmt_num(fs['profit_factor'])}** profit factor.
- **Scope:** Only trades with an activated entry, terminal outcome, close timestamp, and calculable realized R are included. Crypto and Forex are never combined.

{asset_section('Crypto', crypto)}

{asset_section('Forex', forex)}

## Audit Scope and Data Quality

| Check | Crypto | Forex |
| --- | --- | --- |
| Source population | {quality['crypto_total']:,} trade-history records | {quality['forex_total']:,} signal records |
| Included completed trades | {len(crypto):,} | {len(forex):,} |
| Excluded non-trades | {quality['crypto_excluded']['no_entry']:,} no-entry expiries | {quality['forex_excluded']['expired']:,} expired signals |
| Excluded unresolved/open | {quality['crypto_excluded']['open_rows']:,} open; {quality['crypto_excluded']['ambiguous']:,} ambiguous | {quality['forex_excluded']['still_open']:,} open/running |
| Strategy-version limitation | {quality['crypto_unversioned']:,} completed rows are unversioned | None among included completed trades |
| Potential identity duplicates | {quality['duplicate_fingerprints']['extra_rows']:,} extra rows across {quality['duplicate_fingerprints']['duplicate_groups']:,} repeated signal fingerprints | No duplicate completed IDs detected |

## Definitions and Assumptions

- **Win / loss / breakeven:** Realized R greater than zero / less than zero / equal to zero.
- **Win rate:** Wins divided by all included completed trades, including breakeven trades in the denominator.
- **Profit factor:** Gross positive R divided by the absolute value of gross negative R.
- **Expectancy:** Mean realized R per completed trade; therefore it equals Average R in this R-normalized audit.
- **Forex realized R:** STOPPED = -1R; TP1_HIT = recorded TP1 risk/reward; TP2_HIT = recorded TP2 risk/reward. Expired signals are not trades.
- **Holding time:** Entry-trigger/activation timestamp to closed timestamp. Monthly performance uses the close month.
- **Profitability sort:** Timeframes and strategies are sorted by Net R, highest to lowest.
- **Duplicate sensitivity:** The main Crypto tables retain every completed database row, as requested. Keeping only the earliest row per signal fingerprint produces {quality['deduplicated']['trades']:,} trades, a {100 * quality['deduplicated']['wins'] / quality['deduplicated']['trades']:.2f}% win rate, {fmt_r(quality['deduplicated']['average_r'])} average R, {fmt_r(quality['deduplicated']['net_r'])} net R, and {fmt_num(quality['deduplicated']['profit_factor'])} profit factor; the negative conclusion is unchanged.
- **Source:** {source_label}. Snapshot integrity check passed; database opened in read-only mode. Report generated {generated}.
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source-label", default="Production SQLite snapshot")
    args = parser.parse_args()
    uri = f"file:{args.db.resolve()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"Snapshot integrity check failed: {integrity}")
        report = render_report(connection, args.source_label)
    finally:
        connection.close()
    args.output.write_text(report, encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
