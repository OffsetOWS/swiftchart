#!/usr/bin/env python3
"""Conservative Variational Trader Rewards wallet matching proof of concept.

The script deliberately treats a masked address as a *candidate lookup key*, not
as proof of identity.  A full wallet is emitted only when exactly one address in
the configured public trader corpora matches both the visible prefix and suffix.
An X handle is emitted only from an explicit public identity link, currently an
ENS ``com.twitter`` text record whose reverse name is verified forward.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import requests


VARIATIONAL_URL = "https://omni.variational.io/api/bounty/list"
VARIATIONAL_PAGE_URL = "https://omni.variational.io/trader-rewards"
HYPERSTATS_API = "https://v2-api.hyperstats.org/api/traders/top"
HYPERSTATS_PAGE = "https://hyperstats.org/traders"
HYPERLIQUID_OFFICIAL_LEADERBOARD = (
    "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
)
HYPERLIQUID_OFFICIAL_PAGE = "https://app.hyperliquid.xyz/leaderboard"
EGOLDS_URL = "https://egolds.com/leaderboard"
BEACON_URL = "https://beacontrade.io/id/leaderboard"
LABELYX_URL = "https://labelyx.com/leaderboard"
HYPRPULSE_URL = "https://hyprpulse.com/"
ENS_REVERSE_URL = "https://api.ensideas.com/ens/resolve/{value}"
ENS_RECORDS_URL = "https://api.web3identity.com/api/ens/records/{name}"

ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")
MASK_RE = re.compile(r"^(0x[0-9a-fA-F]+)[…\.]{1,3}([0-9a-fA-F]+)$")
X_HANDLE_RE = re.compile(r"^@?([A-Za-z0-9_]{1,15})$")

DEFAULT_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "User-Agent": "variational-rewards-poc/1.0 (+public-data-research)",
}


class CollectionBlocked(RuntimeError):
    """Raised when a public source cannot be collected safely."""


@dataclass
class SourceAddress:
    address: str
    source: str
    evidence_url: str


@dataclass
class Candidate:
    rank: int
    masked_wallet: str
    full_wallet: str = ""
    x_handle: str = ""
    confidence: str = "none"
    evidence: list[str] = field(default_factory=list)
    source_matches: dict[str, list[str]] = field(default_factory=dict)

    def csv_row(self) -> dict[str, str | int]:
        return {
            "rank": self.rank,
            "masked_wallet": self.masked_wallet,
            "full_wallet": self.full_wallet,
            "x_handle": self.x_handle,
            "confidence": self.confidence,
            "evidence": " | ".join(self.evidence),
        }


def request_json(
    session: requests.Session,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout: float = 30,
    retries: int = 2,
) -> Any:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = session.get(url, params=params, timeout=timeout)
            if response.status_code == 402:
                raise CollectionBlocked(
                    f"Payment-required response from {response.url}; no payment was made"
                )
            if response.status_code == 403 and "cloudflare" in response.text.lower():
                raise CollectionBlocked(
                    f"Cloudflare browser challenge blocked {response.url}"
                )
            response.raise_for_status()
            return response.json()
        except CollectionBlocked:
            raise
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise CollectionBlocked(f"Could not read {url}: {last_error}")


def extract_rows(payload: Any) -> list[dict[str, Any]]:
    """Accept common list-envelope shapes used by public JSON APIs."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("entries", "objects", "results", "bounties", "items", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
        if isinstance(value, dict):
            nested = extract_rows(value)
            if nested:
                return nested
    return []


def total_count(payload: Any) -> int | None:
    if not isinstance(payload, dict):
        return None
    candidates: list[Any] = [
        payload.get("object_count"),
        payload.get("total"),
        payload.get("count"),
    ]
    for key in ("pagination", "meta", "data"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            candidates.extend(
                [nested.get("object_count"), nested.get("total"), nested.get("count")]
            )
    for value in candidates:
        if isinstance(value, int) and value >= 0:
            return value
    return None


def normalize_variational_row(row: dict[str, Any], fallback_rank: int) -> dict[str, Any]:
    rank = row.get("rank", fallback_rank)
    address = row.get("address") or row.get("masked_wallet") or row.get("wallet")
    if not isinstance(address, str) or not MASK_RE.fullmatch(address.strip()):
        raise ValueError(f"Invalid masked address at rank {rank!r}: {address!r}")
    return {
        "rank": int(rank),
        "masked_wallet": address.strip().lower().replace("...", "…"),
        "tier": row.get("tier", ""),
        "status": row.get("status", ""),
    }


def load_variational_input(path: Path, limit: int) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8") as handle:
            raw = list(csv.DictReader(handle))
    else:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw = extract_rows(raw)
    rows = [normalize_variational_row(row, i + 1) for i, row in enumerate(raw)]
    rows.sort(key=lambda row: row["rank"])
    return rows[:limit]


def collect_variational(
    session: requests.Session,
    *,
    limit: int,
    page_size: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    expected: int | None = None
    while len(rows) < limit:
        payload = request_json(
            session,
            VARIATIONAL_URL,
            params={
                "limit": min(page_size, limit - len(rows)),
                "offset": offset,
                "order_by": "rank",
                "order": "asc",
            },
        )
        page = extract_rows(payload)
        if expected is None:
            expected = total_count(payload)
        if not page:
            break
        normalized = [
            normalize_variational_row(row, offset + i + 1)
            for i, row in enumerate(page)
        ]
        rows.extend(normalized)
        offset += len(page)
        if expected is not None and offset >= expected:
            break
    rows.sort(key=lambda row: row["rank"])
    if len(rows) < limit:
        raise CollectionBlocked(
            f"Variational returned {len(rows)} rows, fewer than requested {limit}"
        )
    return rows[:limit]


def _hyperstats_page(
    session: requests.Session, offset: int, page_size: int
) -> tuple[list[dict[str, Any]], int | None]:
    payload = request_json(
        session,
        HYPERSTATS_API,
        params={
            "limit": page_size,
            "offset": offset,
            "sortBy": "pnl_30d",
            "order": "desc",
        },
    )
    traders = payload.get("traders", []) if isinstance(payload, dict) else []
    pagination = payload.get("pagination", {}) if isinstance(payload, dict) else {}
    total = pagination.get("total") if isinstance(pagination, dict) else None
    return traders, total if isinstance(total, int) else None


def collect_hyperstats(
    session: requests.Session,
    *,
    workers: int = 8,
    page_size: int = 100,
) -> list[SourceAddress]:
    first, total = _hyperstats_page(session, 0, page_size)
    if total is None:
        raise CollectionBlocked("HyperStats did not return a pagination total")
    pages: dict[int, list[dict[str, Any]]] = {0: first}
    offsets = list(range(page_size, total, page_size))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_hyperstats_page, session, offset, page_size): offset
            for offset in offsets
        }
        for future in as_completed(futures):
            offset = futures[future]
            page, _ = future.result()
            pages[offset] = page
    found: dict[str, SourceAddress] = {}
    for offset in sorted(pages):
        for trader in pages[offset]:
            address = str(trader.get("address", "")).lower()
            if ADDRESS_RE.fullmatch(address):
                found[address] = SourceAddress(
                    address=address,
                    source="HyperStats public Hyperliquid leaderboard",
                    evidence_url=f"https://hyperstats.org/wallet/{address}",
                )
    return list(found.values())


def load_hyperstats_input(path: Path) -> list[SourceAddress]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    traders = payload.get("traders", []) if isinstance(payload, dict) else payload
    result: list[SourceAddress] = []
    for row in traders:
        address = str(row.get("address", "")).lower()
        if ADDRESS_RE.fullmatch(address):
            result.append(
                SourceAddress(
                    address=address,
                    source="HyperStats public Hyperliquid leaderboard",
                    evidence_url=f"https://hyperstats.org/wallet/{address}",
                )
            )
    return result


def parse_official_hyperliquid(payload: Any) -> list[SourceAddress]:
    rows = payload.get("leaderboardRows", []) if isinstance(payload, dict) else []
    result: list[SourceAddress] = []
    for row in rows:
        address = str(row.get("ethAddress", "")).lower()
        if ADDRESS_RE.fullmatch(address):
            result.append(
                SourceAddress(
                    address=address,
                    source="Official Hyperliquid leaderboard",
                    evidence_url=f"https://app.hyperliquid.xyz/explorer/address/{address}",
                )
            )
    return result


def collect_official_hyperliquid(session: requests.Session) -> list[SourceAddress]:
    return parse_official_hyperliquid(
        request_json(session, HYPERLIQUID_OFFICIAL_LEADERBOARD, retries=1)
    )


def load_official_hyperliquid_input(path: Path) -> list[SourceAddress]:
    return parse_official_hyperliquid(json.loads(path.read_text(encoding="utf-8")))


def collect_html_addresses(
    session: requests.Session, url: str, source: str
) -> list[SourceAddress]:
    response = session.get(url, timeout=30)
    response.raise_for_status()
    addresses = sorted({value.lower() for value in ADDRESS_RE.findall(response.text)})
    return [SourceAddress(address=value, source=source, evidence_url=url) for value in addresses]


def matching_addresses(mask: str, sources: Iterable[SourceAddress]) -> dict[str, list[str]]:
    match = MASK_RE.fullmatch(mask)
    if not match:
        return {}
    prefix, suffix = (part.lower() for part in match.groups())
    output: dict[str, set[str]] = {}
    for item in sources:
        if item.address.startswith(prefix) and item.address.endswith(suffix):
            output.setdefault(item.source, set()).add(item.address)
    return {source: sorted(values) for source, values in sorted(output.items())}


def build_candidates(
    rewards: list[dict[str, Any]], sources: list[SourceAddress]
) -> list[Candidate]:
    source_urls = {(item.source, item.address): item.evidence_url for item in sources}
    output: list[Candidate] = []
    for row in rewards:
        candidate = Candidate(rank=row["rank"], masked_wallet=row["masked_wallet"])
        candidate.source_matches = matching_addresses(candidate.masked_wallet, sources)
        unique_addresses = sorted(
            {address for values in candidate.source_matches.values() for address in values}
        )
        if len(unique_addresses) == 1:
            candidate.full_wallet = unique_addresses[0]
            candidate.confidence = "medium"
            source_names = [
                source
                for source, values in candidate.source_matches.items()
                if candidate.full_wallet in values
            ]
            links = sorted(
                {
                    source_urls[(source, candidate.full_wallet)]
                    for source in source_names
                    if (source, candidate.full_wallet) in source_urls
                }
            )
            candidate.evidence.append(
                "Exact masked prefix/suffix; unique across the collected public trader "
                f"corpora ({', '.join(source_names)}): {', '.join(links)}"
            )
        elif len(unique_addresses) > 1:
            candidate.confidence = "ambiguous"
            candidate.evidence.append(
                f"{len(unique_addresses)} public trader addresses match the mask; "
                "full_wallet withheld: " + ", ".join(unique_addresses)
            )
        else:
            candidate.evidence.append("No exact match in the collected public trader corpora")
        output.append(candidate)
    return output


def normalize_x_handle(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    match = X_HANDLE_RE.fullmatch(value)
    return f"@{match.group(1)}" if match else ""


def enrich_ens(session: requests.Session, candidate: Candidate) -> dict[str, Any]:
    if not candidate.full_wallet:
        return {"status": "skipped"}
    address = candidate.full_wallet.lower()
    try:
        reverse = request_json(
            session, ENS_REVERSE_URL.format(value=address), retries=1
        )
    except CollectionBlocked as exc:
        return {"status": "blocked", "reason": str(exc)}
    name = reverse.get("name") if isinstance(reverse, dict) else None
    if not isinstance(name, str) or not name.strip():
        return {"status": "no_reverse"}
    name = name.strip()
    try:
        forward = request_json(
            session, ENS_REVERSE_URL.format(value=name), retries=1
        )
    except CollectionBlocked as exc:
        return {"status": "blocked", "reason": str(exc), "name": name}
    forward_address = str(forward.get("address", "")).lower()
    if forward_address != address:
        return {"status": "forward_mismatch", "name": name}
    candidate.evidence.append(
        f"Verified ENS reverse+forward mapping {name} ↔ {address}: "
        f"https://app.ens.domains/{name}"
    )
    try:
        records = request_json(
            session, ENS_RECORDS_URL.format(name=name), retries=1
        )
    except CollectionBlocked as exc:
        return {"status": "verified", "name": name, "records_blocker": str(exc)}
    text_records = records.get("records", {}) if isinstance(records, dict) else {}
    x_handle = normalize_x_handle(text_records.get("com.twitter"))
    if x_handle:
        candidate.x_handle = x_handle
        candidate.confidence = "high"
        candidate.evidence.append(
            f"ENS {name} explicitly publishes com.twitter={x_handle}: "
            f"https://app.ens.domains/{name}?tab=records"
        )
    return {"status": "verified", "name": name, "x_handle": x_handle}


def enrich_candidates_ens(
    session: requests.Session, candidates: list[Candidate], workers: int
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(enrich_ens, session, candidate): candidate
            for candidate in candidates
            if candidate.full_wallet
        }
        for future in as_completed(futures):
            candidate = futures[future]
            result = future.result()
            diagnostics.append(
                {"rank": candidate.rank, "wallet": candidate.full_wallet, **result}
            )
    diagnostics.sort(key=lambda row: row["rank"])
    return diagnostics


def write_csv(path: Path, candidates: list[Candidate]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "rank",
                "masked_wallet",
                "full_wallet",
                "x_handle",
                "confidence",
                "evidence",
            ],
        )
        writer.writeheader()
        writer.writerows(candidate.csv_row() for candidate in candidates)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def build_summary(
    candidates: list[Candidate],
    sources: list[SourceAddress],
    blockers: list[str],
    ens_diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    source_counts: dict[str, int] = {}
    for item in sources:
        source_counts[item.source] = source_counts.get(item.source, 0) + 1
    return {
        "scope": len(candidates),
        "full_wallet_candidates": sum(bool(item.full_wallet) for item in candidates),
        "ambiguous_masks": sum(item.confidence == "ambiguous" for item in candidates),
        "unmatched_masks": sum(item.confidence == "none" for item in candidates),
        "x_accounts": sum(bool(item.x_handle) for item in candidates),
        "source_address_counts": source_counts,
        "ens": {
            "verified_names": sum(row.get("status") == "verified" for row in ens_diagnostics),
            "diagnostics": ens_diagnostics,
        },
        "blockers": blockers,
        "sources": {
            "variational": VARIATIONAL_PAGE_URL,
            "hyperstats": HYPERSTATS_PAGE,
            "hyperliquid_official": HYPERLIQUID_OFFICIAL_PAGE,
            "egolds": EGOLDS_URL,
            "beacon": BEACON_URL,
            "labelyx": LABELYX_URL,
            "hyprpulse": HYPRPULSE_URL,
            "ens_protocol": "https://docs.ens.domains/learn/resolution/",
            "ens_reverse_gateway": "https://api.ensideas.com/",
            "ens_text_records": "https://api.web3identity.com/api/ens/records/{name}",
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=100, help="Variational ranks to process")
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--variational-input", type=Path)
    parser.add_argument("--hyperstats-input", type=Path)
    parser.add_argument("--hyperliquid-official-input", type=Path)
    parser.add_argument("--egolds-input", type=Path)
    parser.add_argument("--beacon-input", type=Path)
    parser.add_argument("--labelyx-input", type=Path)
    parser.add_argument("--hyprpulse-input", type=Path)
    parser.add_argument(
        "--skip-official-hyperliquid",
        action="store_true",
        help="Skip the official Hyperliquid public leaderboard corpus",
    )
    parser.add_argument(
        "--skip-ens", action="store_true", help="Skip ENS reverse and text-record enrichment"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("variational_rewards/output/top100_matches.csv"),
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=Path("variational_rewards/output/top100_summary.json"),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.limit <= 0 or args.limit > 10_000:
        raise SystemExit("--limit must be between 1 and 10000")
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    blockers: list[str] = []

    if args.variational_input:
        rewards = load_variational_input(args.variational_input, args.limit)
    else:
        try:
            rewards = collect_variational(
                session, limit=args.limit, page_size=args.page_size
            )
        except CollectionBlocked as exc:
            raise SystemExit(
                f"Variational collection blocked: {exc}. Export the public rows from a "
                "browser session and rerun with --variational-input PATH."
            ) from exc

    if args.hyperstats_input:
        sources = load_hyperstats_input(args.hyperstats_input)
    else:
        sources = collect_hyperstats(session, workers=args.workers)

    if not args.skip_official_hyperliquid:
        try:
            if args.hyperliquid_official_input:
                sources.extend(
                    load_official_hyperliquid_input(args.hyperliquid_official_input)
                )
            else:
                sources.extend(collect_official_hyperliquid(session))
        except (CollectionBlocked, OSError, ValueError) as exc:
            blockers.append(f"Official Hyperliquid leaderboard unavailable: {exc}")

    for url, label, input_path in (
        (EGOLDS_URL, "EGOLDS public Hyperliquid leaderboard", args.egolds_input),
        (BEACON_URL, "Beacon public Hyperliquid leaderboard", args.beacon_input),
        (LABELYX_URL, "LabelYX public Hyperliquid leaderboard", args.labelyx_input),
        (HYPRPULSE_URL, "HyprPulse public Hyperliquid trader page", args.hyprpulse_input),
    ):
        try:
            if input_path:
                text = input_path.read_text(encoding="utf-8")
                addresses = sorted({value.lower() for value in ADDRESS_RE.findall(text)})
                sources.extend(SourceAddress(value, label, url) for value in addresses)
            else:
                sources.extend(collect_html_addresses(session, url, label))
        except (requests.RequestException, OSError) as exc:
            blockers.append(f"{label} unavailable: {exc}")

    candidates = build_candidates(rewards, sources)
    ens_diagnostics: list[dict[str, Any]] = []
    if not args.skip_ens:
        ens_diagnostics = enrich_candidates_ens(
            session, candidates, workers=min(args.workers, 8)
        )

    blockers.append(
        "Identity enrichment is intentionally separate; run enrich_identities.py after "
        "wallet resolution. Mask-only matches are never treated as identity evidence."
    )
    write_csv(args.output, candidates)
    summary = build_summary(candidates, sources, blockers, ens_diagnostics)
    write_json(args.summary, summary)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
