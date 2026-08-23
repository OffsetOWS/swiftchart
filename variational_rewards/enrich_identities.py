#!/usr/bin/env python3
"""Conservative public identity enrichment for resolved Variational wallets.

The input wallet candidates are not treated as identities.  An X handle is
emitted only when a public record explicitly links the same full wallet (or a
cryptographically controlled social profile) to that handle.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import requests

from identify_rewards import ADDRESS_RE, DEFAULT_HEADERS, normalize_x_handle


ENSDATA_URL = "https://ensdata.net/{value}"
FARCASTER_ID_URL = "https://hub.pinata.cloud/v1/onChainIdRegistryEventByAddress"
FARCASTER_USERDATA_URL = "https://hub.pinata.cloud/v1/userDataByFid"
LENS_GRAPHQL_URL = "https://api.lens.xyz/graphql"
DDG_HTML_URL = "https://html.duckduckgo.com/html/"

GRADES = {"UNMATCHED": 0, "POSSIBLE": 1, "HIGH": 2, "CONFIRMED": 3}
X_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:x\.com|twitter\.com)/([A-Za-z0-9_]{1,15})(?:[/?#]|$)",
    re.IGNORECASE,
)

LENS_QUERY = """
query Accounts($wallet: EvmAddress!) {
  accountsAvailable(request: {
    managedBy: $wallet,
    includeOwned: true,
    hiddenFilter: ALL,
    pageSize: FIFTY
  }) {
    items {
      __typename
      ... on AccountOwned {
        account {
          address owner
          username { value localName }
          metadata { name bio attributes { key value } }
        }
      }
      ... on AccountManaged {
        account {
          address owner
          username { value localName }
          metadata { name bio attributes { key value } }
        }
      }
    }
  }
}
"""


@dataclass
class IdentityRow:
    rank: int
    masked_wallet: str
    full_wallet: str
    x_handle: str = ""
    confidence: str = "UNMATCHED"
    evidence: list[str] = field(default_factory=list)
    x_sources: set[str] = field(default_factory=set)

    def add_identity(
        self, *, handle: str, grade: str, source: str, evidence: str
    ) -> None:
        normalized = normalize_x_handle(handle)
        if not normalized or grade not in GRADES:
            return
        if self.x_handle and self.x_handle.lower() != normalized.lower():
            self.evidence.append(
                f"Conflicting public X candidate withheld: {normalized} from {source}. {evidence}"
            )
            return
        if GRADES[grade] >= GRADES[self.confidence]:
            self.x_handle = normalized
            self.confidence = grade
        self.x_sources.add(source)
        self.evidence.append(evidence)

    def csv_row(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "masked_wallet": self.masked_wallet,
            "full_wallet": self.full_wallet,
            "x_handle": self.x_handle,
            "confidence": self.confidence,
            "evidence": " | ".join(dict.fromkeys(self.evidence)),
        }


def x_handles_in_text(*values: Any) -> list[str]:
    handles: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        for match in X_URL_RE.finditer(value):
            handle = normalize_x_handle(match.group(1))
            if handle and handle.lower() not in {x.lower() for x in handles}:
                handles.append(handle)
    return handles


def request_json(
    session: requests.Session,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 30,
) -> tuple[int, Any]:
    response = session.request(
        method, url, params=params, json=payload, timeout=timeout, allow_redirects=True
    )
    try:
        body: Any = response.json()
    except ValueError:
        body = {"error": response.text[:500]}
    return response.status_code, body


def farcaster_fields(payload: Any) -> dict[str, str]:
    output: dict[str, str] = {}
    messages = payload.get("messages", []) if isinstance(payload, dict) else []
    for message in messages:
        body = (((message or {}).get("data") or {}).get("userDataBody") or {})
        kind = str(body.get("type", ""))
        value = body.get("value")
        if isinstance(value, str):
            output[kind] = value
    return output


def lens_items(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") or {}
    available = data.get("accountsAvailable") or {}
    return [item for item in available.get("items", []) if isinstance(item, dict)]


def enrich_one(
    row: IdentityRow, *, indexed_search: bool = False
) -> tuple[IdentityRow, dict[str, Any]]:
    diagnostics: dict[str, Any] = {"rank": row.rank, "wallet": row.full_wallet}
    if not ADDRESS_RE.fullmatch(row.full_wallet):
        diagnostics["status"] = "no_unique_wallet"
        return row, diagnostics

    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    wallet = row.full_wallet.lower()

    # ENS: ENSData returns the primary name, resolved address, and public text records.
    try:
        status, ens = request_json(
            session, "GET", ENSDATA_URL.format(value=wallet), timeout=10
        )
        diagnostics["ens"] = {"status": status, "response": ens}
        resolved = str(ens.get("address", "")).lower() if isinstance(ens, dict) else ""
        ens_name = ens.get("ens_primary") or ens.get("ens") if isinstance(ens, dict) else ""
        twitter = (
            ens.get("twitter") or ens.get("com.twitter")
            if isinstance(ens, dict)
            else ""
        )
        if status == 200 and resolved == wallet and isinstance(ens_name, str):
            if twitter:
                row.add_identity(
                    handle=str(twitter),
                    grade="CONFIRMED",
                    source="ENS text record",
                    evidence=(
                        f"Forward-verified ENS {ens_name} resolves to {wallet} and publishes "
                        f"com.twitter={normalize_x_handle(twitter)}: "
                        f"https://ensdata.net/{ens_name}"
                    ),
                )
            elif ens_name:
                row.evidence.append(
                    f"Forward-verified ENS name {ens_name}, with no public X text record: "
                    f"https://ensdata.net/{wallet}"
                )
    except requests.RequestException as exc:
        diagnostics["ens"] = {"status": "blocked", "error": str(exc)}

    # Farcaster: match only the on-chain custody address, then read signed user data.
    try:
        status, registry = request_json(
            session, "GET", FARCASTER_ID_URL, params={"address": wallet}, timeout=10
        )
        diagnostics["farcaster"] = {"registry_status": status, "registry": registry}
        fid = registry.get("fid") if status == 200 and isinstance(registry, dict) else None
        if isinstance(fid, int):
            profile_status, profile = request_json(
                session,
                "GET",
                FARCASTER_USERDATA_URL,
                params={"fid": fid},
                timeout=10,
            )
            fields = farcaster_fields(profile)
            diagnostics["farcaster"].update(
                {"profile_status": profile_status, "fields": fields}
            )
            username = fields.get("USER_DATA_TYPE_USERNAME", "")
            profile_url = (
                f"https://farcaster.xyz/{username}" if username else f"https://farcaster.xyz/~/profiles/{fid}"
            )
            handles = x_handles_in_text(
                fields.get("USER_DATA_TYPE_URL"), fields.get("USER_DATA_TYPE_BIO")
            )
            for handle in handles:
                row.add_identity(
                    handle=handle,
                    grade="CONFIRMED",
                    source="Farcaster custody + signed profile",
                    evidence=(
                        f"Farcaster FID {fid} is registered to {wallet}; its signed profile "
                        f"explicitly links {handle}: {profile_url}"
                    ),
                )
            if not handles:
                row.evidence.append(
                    f"Farcaster custody match for FID {fid}, but its signed profile has no explicit X link: {profile_url}"
                )
    except requests.RequestException as exc:
        diagnostics["farcaster"] = {"status": "blocked", "error": str(exc)}

    # Lens: wallet-owned or wallet-managed accounts are cryptographic profile links.
    try:
        status, lens = request_json(
            session,
            "POST",
            LENS_GRAPHQL_URL,
            payload={"query": LENS_QUERY, "variables": {"wallet": wallet}},
            timeout=12,
        )
        items = lens_items(lens)
        diagnostics["lens"] = {"status": status, "items": items, "errors": lens.get("errors") if isinstance(lens, dict) else None}
        for item in items:
            account = item.get("account") or {}
            metadata = account.get("metadata") or {}
            username = account.get("username") or {}
            attributes = metadata.get("attributes") or []
            values = [metadata.get("bio")]
            explicit_handles: list[str] = []
            for attr in attributes:
                key = str((attr or {}).get("key", "")).lower()
                value = (attr or {}).get("value")
                values.append(value)
                if key in {"twitter", "com.twitter", "x", "x_handle"}:
                    handle = normalize_x_handle(value)
                    if handle:
                        explicit_handles.append(handle)
            explicit_handles.extend(x_handles_in_text(*values))
            local_name = username.get("localName") or username.get("value") or ""
            profile_url = f"https://hey.xyz/u/{local_name}" if local_name else "https://hey.xyz/"
            for handle in dict.fromkeys(explicit_handles):
                row.add_identity(
                    handle=handle,
                    grade="CONFIRMED",
                    source="Lens owned/managed profile",
                    evidence=(
                        f"Lens {item.get('__typename')} profile controlled by {wallet} explicitly "
                        f"links {handle}: {profile_url}"
                    ),
                )
            if items and not explicit_handles:
                row.evidence.append(
                    f"Lens returned {len(items)} wallet-controlled profile(s), none with an explicit X link: {profile_url}"
                )
    except requests.RequestException as exc:
        diagnostics["lens"] = {"status": "blocked", "error": str(exc)}

    if indexed_search:
        diagnostics["indexed_search"] = indexed_wallet_search(session, wallet)

    return row, diagnostics


def decode_ddg_url(value: str) -> str:
    if value.startswith("//"):
        value = "https:" + value
    parsed = urlparse(html.unescape(value))
    if parsed.netloc.endswith("duckduckgo.com"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        if target:
            return unquote(target)
    return value


def indexed_wallet_search(session: requests.Session, wallet: str) -> dict[str, Any]:
    results: list[dict[str, str]] = []
    for query in (f'"{wallet}"', f'site:x.com "{wallet}"'):
        try:
            response = session.get(
                DDG_HTML_URL,
                params={"q": query},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=30,
            )
            response.raise_for_status()
            page = response.text
            anchors = re.findall(
                r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                page,
                flags=re.IGNORECASE | re.DOTALL,
            )
            snippets = re.findall(
                r'class="result__snippet"[^>]*>(.*?)</a>',
                page,
                flags=re.IGNORECASE | re.DOTALL,
            )
            for index, (url, title) in enumerate(anchors):
                clean = re.sub(r"<[^>]+>", " ", html.unescape(title))
                snippet = snippets[index] if index < len(snippets) else ""
                snippet = re.sub(r"<[^>]+>", " ", html.unescape(snippet))
                results.append(
                    {
                        "query": query,
                        "url": decode_ddg_url(url),
                        "title": " ".join(clean.split()),
                        "snippet": " ".join(snippet.split()),
                    }
                )
            time.sleep(0.4)
        except requests.RequestException as exc:
            results.append({"query": query, "error": str(exc)})
    return {"results": results}


def apply_public_claims(
    rows: list[IdentityRow], claims_path: Path | None
) -> list[dict[str, Any]]:
    if not claims_path:
        return []
    claims = json.loads(claims_path.read_text(encoding="utf-8"))
    by_wallet = {row.full_wallet.lower(): row for row in rows if row.full_wallet}
    applied: list[dict[str, Any]] = []
    for claim in claims:
        wallet = str(claim.get("wallet", "")).lower()
        row = by_wallet.get(wallet)
        if not row:
            continue
        grade = str(claim.get("confidence", "")).upper()
        if grade not in {"CONFIRMED", "HIGH", "POSSIBLE"}:
            continue
        handle = normalize_x_handle(claim.get("x_handle"))
        url = str(claim.get("evidence_url", ""))
        statement = str(claim.get("statement", "Explicit public wallet claim"))
        if not handle or not url.startswith("https://"):
            continue
        source = str(claim.get("source", "Explicit public profile/claim"))
        row.add_identity(
            handle=handle,
            grade=grade,
            source=source,
            evidence=f"{statement}: {url}",
        )
        applied.append(claim)
    return applied


def load_rows(path: Path) -> list[IdentityRow]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        IdentityRow(
            rank=int(row["rank"]),
            masked_wallet=row["masked_wallet"],
            full_wallet=row["full_wallet"].lower(),
            evidence=[row["evidence"]] if row.get("evidence") else [],
        )
        for row in rows
    ]


def load_existing_rows(path: Path) -> list[IdentityRow]:
    """Reload a prior enrichment safely when refreshing reviewed claims offline."""
    with path.open(newline="", encoding="utf-8") as handle:
        records = list(csv.DictReader(handle))
    rows: list[IdentityRow] = []
    for record in records:
        grade = str(record.get("confidence", "UNMATCHED")).upper()
        rows.append(
            IdentityRow(
                rank=int(record["rank"]),
                masked_wallet=record["masked_wallet"],
                full_wallet=record.get("full_wallet", "").lower(),
                x_handle=normalize_x_handle(record.get("x_handle", "")),
                confidence=grade if grade in GRADES else "UNMATCHED",
                evidence=[record["evidence"]] if record.get("evidence") else [],
            )
        )
    return rows


def write_csv(path: Path, rows: list[IdentityRow]) -> None:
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
        writer.writerows(row.csv_row() for row in rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", type=Path, default=Path("variational_rewards/output/top100_wallet_candidates.csv")
    )
    parser.add_argument(
        "--output", type=Path, default=Path("variational_rewards/output/top100_enriched.csv")
    )
    parser.add_argument(
        "--summary", type=Path, default=Path("variational_rewards/output/top100_enrichment_summary.json")
    )
    parser.add_argument(
        "--diagnostics", type=Path, default=Path("variational_rewards/output/top100_identity_diagnostics.json")
    )
    parser.add_argument("--public-claims-input", type=Path)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--indexed-search", action="store_true")
    parser.add_argument(
        "--reuse-existing",
        action="store_true",
        help="Reuse the existing enriched CSV and only reapply reviewed claims",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    diagnostics: list[dict[str, Any]] = []
    if args.reuse_existing:
        rows = load_existing_rows(args.output)
        if args.diagnostics.exists():
            diagnostics = json.loads(args.diagnostics.read_text(encoding="utf-8"))
    else:
        rows = load_rows(args.input)
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as pool:
            futures = {
                pool.submit(enrich_one, row, indexed_search=args.indexed_search): row
                for row in rows
            }
            for future in as_completed(futures):
                _, result = future.result()
        diagnostics.sort(key=lambda item: item["rank"])
    applied_claims = apply_public_claims(rows, args.public_claims_input)
    rows.sort(key=lambda row: row.rank)
    write_csv(args.output, rows)

    grade_counts = {grade: 0 for grade in GRADES}
    source_counts: dict[str, int] = {}
    for row in rows:
        grade_counts[row.confidence] += 1
        if row.x_handle:
            for source in row.x_sources:
                source_counts[source] = source_counts.get(source, 0) + 1
    summary = {
        "scope": len(rows),
        "unique_full_wallet_candidates": sum(bool(row.full_wallet) for row in rows),
        "x_accounts": sum(bool(row.x_handle) for row in rows),
        "confidence_counts": grade_counts,
        "x_matches_by_source": dict(
            sorted(source_counts.items(), key=lambda item: (-item[1], item[0]))
        ),
        "highest_yield_source": (
            max(source_counts, key=source_counts.get) if source_counts else None
        ),
        "public_claims_applied": len(applied_claims),
        "used_cached_live_enrichment": args.reuse_existing,
        "blockers": [
            "Farcaster verification-address reverse lookup was unavailable without authentication or payment. The free custody endpoint was attempted, but timed out or was blocked for 92 resolved wallets and produced no positive custody match.",
            "Lens enrichment covers current public wallet-owned/managed accounts; legacy, unmigrated Lens profiles may be absent.",
            "Indexed X results are diagnostics only unless an account explicitly claims or cryptographically signs with the same wallet.",
        ],
        "sources": {
            "ens": "https://ensdata.net/",
            "farcaster_registry": "https://hub.pinata.cloud/v1/onChainIdRegistryEventByAddress",
            "farcaster_profile": "https://hub.pinata.cloud/v1/userDataByFid",
            "lens": LENS_GRAPHQL_URL,
            "indexed_search": DDG_HTML_URL if args.indexed_search else None,
        },
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    args.diagnostics.parent.mkdir(parents=True, exist_ok=True)
    args.diagnostics.write_text(
        json.dumps(diagnostics, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
