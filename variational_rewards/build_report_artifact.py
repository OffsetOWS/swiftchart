#!/usr/bin/env python3
"""Build the canonical portable report artifact from the reviewed POC outputs."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
CSV_PATH = ROOT / "output" / "top100_enriched.csv"
SUMMARY_PATH = ROOT / "output" / "top100_enrichment_summary.json"
WALLET_SUMMARY_PATH = ROOT / "output" / "top100_wallet_candidates_summary.json"
OUTPUT_PATH = ROOT / "output" / "top100_enrichment_report_artifact.json"


def main() -> None:
    with CSV_PATH.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    summary = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
    wallet_summary = json.loads(WALLET_SUMMARY_PATH.read_text(encoding="utf-8"))
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    sources = [
        {
            "id": "match_results",
            "label": "Reviewed top-100 matching output",
            "path": "output/top100_enriched.csv",
            "query": {
                "engine": "duckdb",
                "language": "sql",
                "sql": "SELECT rank, masked_wallet, full_wallet, x_handle, confidence, evidence FROM read_csv_auto('output/top100_enriched.csv') ORDER BY rank",
                "description": "Reads the reviewed, uniquely resolved top-100 output in rank order.",
            },
        },
        {"id": "variational", "label": "Variational Trader Rewards", "url": "https://omni.variational.io/trader-rewards"},
        {"id": "hyperstats", "label": "HyperStats public Hyperliquid leaderboard", "url": "https://hyperstats.org/traders"},
        {"id": "hyperliquid", "label": "Official Hyperliquid leaderboard", "url": "https://app.hyperliquid.xyz/leaderboard"},
        {"id": "egolds", "label": "EGOLDS public Hyperliquid leaderboard", "url": "https://egolds.com/leaderboard"},
        {"id": "beacon", "label": "Beacon public Hyperliquid leaderboard", "url": "https://beacontrade.io/id/leaderboard"},
        {"id": "labelyx", "label": "LabelYX public Hyperliquid leaderboard", "url": "https://labelyx.com/leaderboard"},
        {"id": "hyprpulse", "label": "HyprPulse public trader page", "url": "https://hyprpulse.com/"},
        {"id": "ens", "label": "ENS public enrichment", "url": "https://ensdata.net/"},
        {"id": "farcaster", "label": "Farcaster public Hub", "url": "https://hub.pinata.cloud/"},
        {"id": "lens", "label": "Lens public GraphQL API", "url": "https://api.lens.xyz/graphql"},
    ]
    source_index = [
        {
            "id": item["id"],
            "label": item["label"],
            **({"url": item["url"]} if "url" in item else {"path": item["path"]}),
        }
        for item in sources
    ]
    metrics = [
        {"metric": "Unique full-wallet candidates", "value": wallet_summary["full_wallet_candidates"]},
        {"metric": "Ambiguous masks withheld", "value": wallet_summary["ambiguous_masks"]},
        {"metric": "No match in collected corpora", "value": wallet_summary["unmatched_masks"]},
        {"metric": "Qualifying X accounts", "value": summary["x_accounts"]},
    ]
    artifact = {
        "surface": "report",
        "manifest": {
            "version": 1,
            "surface": "report",
            "title": "Variational Trader Rewards — top-100 identity enrichment",
            "description": "Conservative wallet resolution and public wallet-to-X evidence review.",
            "generatedAt": generated_at,
            "cards": [
                {
                    "id": "candidate_count",
                    "description": "Masks with exactly one matching address across the collected public trader corpora.",
                    "dataset": "summary_metrics",
                    "sourceId": "match_results",
                    "filter": {"metric": "Unique full-wallet candidates"},
                    "metrics": [{"label": "Unique candidates", "field": "value", "format": "number"}],
                },
                {
                    "id": "ambiguous_count",
                    "description": "Masks matching more than one address; full wallet was withheld.",
                    "dataset": "summary_metrics",
                    "sourceId": "match_results",
                    "filter": {"metric": "Ambiguous masks withheld"},
                    "metrics": [{"label": "Ambiguous", "field": "value", "format": "number"}],
                },
                {
                    "id": "unmatched_count",
                    "description": "Masks with no exact prefix-and-suffix match in the collected corpora.",
                    "dataset": "summary_metrics",
                    "sourceId": "match_results",
                    "filter": {"metric": "No match in collected corpora"},
                    "metrics": [{"label": "Unmatched", "field": "value", "format": "number"}],
                },
                {
                    "id": "x_count",
                    "description": "Handles backed by an explicit verified public ownership link.",
                    "dataset": "summary_metrics",
                    "sourceId": "match_results",
                    "filter": {"metric": "Qualifying X accounts"},
                    "metrics": [{"label": "Qualifying X accounts", "field": "value", "format": "number"}],
                },
            ],
            "charts": [
                {
                    "id": "resolution_outcomes",
                    "title": "Wallet-resolution outcomes",
                    "subtitle": "Adding broader corpora resolved 11 more masks while preserving ambiguity checks.",
                    "type": "bar",
                    "dataset": "resolution_outcomes",
                    "sourceId": "match_results",
                    "valueFormat": "number",
                    "encodings": {
                        "x": {"field": "outcome", "type": "nominal", "label": "Outcome"},
                        "y": {"field": "count", "type": "quantitative", "label": "Wallets"},
                        "tooltip": [{"field": "share", "type": "quantitative", "label": "Share", "format": "percent"}],
                    },
                }
            ],
            "tables": [
                {
                    "id": "match_detail",
                    "title": "Top-100 reviewed results",
                    "subtitle": "Unique-only output; ambiguous candidates appear only in evidence.",
                    "dataset": "matches",
                    "sourceId": "match_results",
                    "defaultSort": {"field": "rank", "direction": "asc"},
                    "columns": [
                        {"field": "rank", "label": "Rank", "format": "number"},
                        {"field": "masked_wallet", "label": "Masked wallet"},
                        {"field": "full_wallet", "label": "Full wallet"},
                        {"field": "x_handle", "label": "X handle"},
                        {"field": "confidence", "label": "Confidence"},
                        {"field": "evidence", "label": "Evidence"},
                    ],
                }
            ],
            "sources": source_index,
            "blocks": [
                {"id": "title", "type": "markdown", "body": "# Variational Trader Rewards — top-100 identity enrichment"},
                {
                    "id": "technical_summary",
                    "type": "markdown",
                    "sourceId": "match_results",
                    "body": "## Technical summary\n\nThe expanded public trader corpus produced **93 unique full-wallet candidates** from 100 masks; 3 are ambiguous and 4 remain unmatched. Identity review found **one POSSIBLE X mapping** and no HIGH or CONFIRMED mappings. The sole match is an explicit third-party biography linking the full wallet and handle, so it is deliberately not upgraded to ownership proof.",
                },
                {"id": "metrics", "type": "metric-strip", "cardIds": ["candidate_count", "ambiguous_count", "unmatched_count", "x_count"]},
                {"id": "outcomes", "type": "chart", "chartId": "resolution_outcomes"},
                {
                    "id": "method",
                    "type": "markdown",
                    "body": "## Scope, definitions, and method\n\nScope remains ranks 1–100. Full wallets require exactly one prefix-and-suffix match across HyperStats, the official Hyperliquid leaderboard, EGOLDS, Beacon, LabelYX, and HyprPulse. Identity enrichment checks forward-verified ENS records, Farcaster custody plus signed user data, Lens wallet-controlled profiles, and reviewed public pages. CONFIRMED requires cryptographic or owner-controlled evidence; HIGH requires an explicit self-claim; POSSIBLE permits an explicit third-party page; simple mentions and mask-only matches remain UNMATCHED.",
                },
                {"id": "detail", "type": "table", "tableId": "match_detail", "layout": "full"},
                {
                    "id": "limitations",
                    "type": "markdown",
                    "body": "## Limitations and blockers\n\nPublic leaderboards are snapshots and remain incomplete. Eleven forward-verified ENS names and three wallet-controlled Lens profiles exposed no X link. The free Farcaster Hub custody endpoint was slow and a verification-address reverse lookup required authentication or payment; no payment was authorized or made. Indexed X search did not surface an explicit self-claim among reviewed candidates. Legacy or unmigrated social profiles can therefore be missed.",
                },
                {
                    "id": "next_steps",
                    "type": "markdown",
                    "body": "## Decision before scaling\n\nDo not scale yet. First obtain an authorized bulk Farcaster verification lookup, add a reproducible legacy Lens path, and preserve timestamped corpus snapshots. The broader corpus already turned one prior unique match into an ambiguity, showing why every expansion must rerun collision checks.",
                },
            ],
        },
        "snapshot": {
            "version": 1,
            "generatedAt": generated_at,
            "status": "ready",
            "datasets": {
                "summary_metrics": metrics,
                "resolution_outcomes": [
                    {"outcome": "Unique candidate", "count": wallet_summary["full_wallet_candidates"], "share": wallet_summary["full_wallet_candidates"] / wallet_summary["scope"]},
                    {"outcome": "Ambiguous / withheld", "count": wallet_summary["ambiguous_masks"], "share": wallet_summary["ambiguous_masks"] / wallet_summary["scope"]},
                    {"outcome": "No match", "count": wallet_summary["unmatched_masks"], "share": wallet_summary["unmatched_masks"] / wallet_summary["scope"]},
                ],
                "matches": [{**row, "rank": int(row["rank"])} for row in rows],
            },
            "accessIssues": [],
        },
        "sources": sources,
    }
    OUTPUT_PATH.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(OUTPUT_PATH)


if __name__ == "__main__":
    main()
