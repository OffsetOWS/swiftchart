#!/usr/bin/env python3
"""Fetch real Binance USD-M Futures 4h candles for the frozen lifecycle failures.

Input manifest entries give the exact UTC [start, end) window for each pair.
The script reads Binance Vision ZIP archives, verifies continuous 4h coverage,
and writes the StoredExchange JSON fixture format. It never fills gaps.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
import csv
import io
import json
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

BASE = 'https://data.binance.vision/data/futures/um'
INTERVAL_LABEL = '4h'
INTERVAL_MS = 4 * 60 * 60 * 1000
USER_AGENT = 'swiftchart-offline-soak-fixture/1.0'


def parse_time(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError(f'Expected an explicit UTC offset: {value}')
    return dt.astimezone(UTC)


def download(url: str) -> bytes:
    last_error = None
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
            with urllib.request.urlopen(request, timeout=45) as response:
                if response.status != 200:
                    raise RuntimeError(f'HTTP {response.status}: {url}')
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise FileNotFoundError(f'Binance archive not found: {url}') from exc
            last_error = exc
        except Exception as exc:  # network retries only; no data transformation
            last_error = exc
        if attempt < 3:
            time.sleep(2 ** attempt)
    raise RuntimeError(f'Unable to fetch {url}: {last_error}')


def archive_urls(symbol: str, start: datetime, end: datetime):
    """Prefer whole monthly archives, falling back to official daily archives."""
    month = datetime(start.year, start.month, 1, tzinfo=UTC)
    last = datetime((end - timedelta(milliseconds=1)).year,
                    (end - timedelta(milliseconds=1)).month, 1, tzinfo=UTC)
    while month <= last:
        next_month = datetime(month.year + (month.month == 12),
                              1 if month.month == 12 else month.month + 1, 1, tzinfo=UTC)
        range_start, range_end = max(start, month), min(end, next_month)
        prefix = f'{symbol}-{INTERVAL_LABEL}-{month:%Y-%m}'
        monthly = f'{BASE}/monthly/klines/{symbol}/{INTERVAL_LABEL}/{prefix}.zip'
        try:
            yield monthly, range_start, range_end
        except GeneratorExit:
            raise
        month = next_month


def parse_archive(content: bytes, url: str):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = [name for name in archive.namelist() if name.lower().endswith('.csv')]
        if len(members) != 1:
            raise ValueError(f'Expected one CSV in {url}, found {members}')
        with archive.open(members[0]) as raw:
            text = io.TextIOWrapper(raw, encoding='utf-8')
            rows = []
            for row in csv.reader(text):
                if not row:
                    continue
                # Binance kline CSV: open time, OHLC, volume, close time, ...
                try:
                    opened = int(row[0])
                    close_ms = int(row[6])
                    vals = [float(row[i]) for i in (1, 2, 3, 4, 5)]
                except (ValueError, IndexError):
                    # Archives normally have no heading; tolerate a heading only.
                    if row[0].lower().replace('_', ' ').startswith('open time'):
                        continue
                    raise ValueError(f'Malformed kline row in {url}: {row[:7]}')
                rows.append((opened, close_ms, vals))
            return rows


def daily_urls(symbol: str, start: datetime, end: datetime):
    day = datetime(start.year, start.month, start.day, tzinfo=UTC)
    last = datetime((end - timedelta(milliseconds=1)).year,
                    (end - timedelta(milliseconds=1)).month,
                    (end - timedelta(milliseconds=1)).day, tzinfo=UTC)
    while day <= last:
        name = f'{symbol}-{INTERVAL_LABEL}-{day:%Y-%m-%d}.zip'
        yield f'{BASE}/daily/klines/{symbol}/{INTERVAL_LABEL}/{name}'
        day += timedelta(days=1)


def fetch_pair(pair: dict, output: Path):
    symbol = pair['symbol']
    start, end = parse_time(pair['start']), parse_time(pair['end'])
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    if start_ms % INTERVAL_MS or end_ms % INTERVAL_MS or end_ms <= start_ms:
        raise ValueError(f'{symbol}: start/end must be increasing 4h boundaries')
    bars, urls = {}, []
    # Monthly archive files avoid many network round trips for completed months.
    for monthly_url, chunk_start, chunk_end in archive_urls(symbol, start, end):
        try:
            print(f'GET {monthly_url}', flush=True)
            payload = download(monthly_url)
            urls.append(monthly_url)
            for opened, close_ms, values in parse_archive(payload, monthly_url):
                if start_ms <= opened < end_ms and close_ms + 1 <= end_ms:
                    bars[opened] = values
        except FileNotFoundError:
            for daily_url in daily_urls(symbol, chunk_start, chunk_end):
                print(f'GET {daily_url}', flush=True)
                payload = download(daily_url)
                urls.append(daily_url)
                for opened, close_ms, values in parse_archive(payload, daily_url):
                    if start_ms <= opened < end_ms and close_ms + 1 <= end_ms:
                        bars[opened] = values
    expected = list(range(start_ms, end_ms, INTERVAL_MS))
    missing = [t for t in expected if t not in bars]
    if missing:
        first = datetime.fromtimestamp(missing[0] / 1000, UTC).isoformat()
        last_missing = datetime.fromtimestamp(missing[-1] / 1000, UTC).isoformat()
        raise ValueError(f'{symbol}: Binance archive coverage missing {len(missing)} real 4h bars, {first} through {last_missing}')
    now = datetime.now(UTC).isoformat()
    fixture = {
        'symbol': symbol,
        'timeframe': '4h',
        'requested_start': start.isoformat(),
        'requested_end': end.isoformat(),
        'fetched_at': now,
        'source': 'Binance USD-M Futures public kline archive',
        'source_endpoint': f'{BASE}/{{monthly|daily}}/klines/{symbol}/4h/{{archive}}.zip',
        'source_urls': urls,
        'candles': [
            {'t': opened, 'o': values[0], 'h': values[1], 'l': values[2], 'c': values[3], 'v': values[4]}
            for opened, values in sorted(bars.items())
        ],
    }
    path = output / f'{symbol}_4h.json'
    path.write_text(json.dumps(fixture, separators=(',', ':')) + '\n')
    print(f'WROTE {path} candles={len(bars)} real Binance bars', flush=True)
    return symbol, len(bars), len(urls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=Path('fixtures/crypto_soak_4h/manifest.json'))
    parser.add_argument('--output', type=Path, default=Path('fixtures/crypto_soak_4h'))
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    errors, results = [], []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(fetch_pair, pair, args.output): pair['symbol'] for pair in manifest['pairs']}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as exc:
                errors.append((futures[future], str(exc)))
    print(f'Completed: {len(results)}/{len(manifest["pairs"])} pairs; {sum(n for _, n, _ in results)} real 4h bars; {sum(n for _, _, n in results)} archives')
    if errors:
        for symbol, reason in sorted(errors):
            print(f'ERROR {symbol}: {reason}')
        raise SystemExit(1)


if __name__ == '__main__':
    main()
