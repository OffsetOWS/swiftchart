"""Isolated offline API runner used by crypto_soak; never a production entry point."""
from __future__ import annotations

import asyncio
import cProfile
import faulthandler
import json
import logging
import os
from pathlib import Path
import re
import resource
import signal
import socket
import sqlite3
import sys
import threading
import time

ROOT = Path(os.environ['SOAK_CODE_ROOT']).resolve()
OUTPUT = Path(os.environ['SOAK_OUTPUT']).resolve()
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
sys.dont_write_bytecode = True
os.chdir(OUTPUT)
# No inherited application environment, live credentials or outbound sockets.
_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex


def local_only(address):
    if isinstance(address, tuple) and address[0] not in {'127.0.0.1', 'localhost', '::1'}:
        raise RuntimeError('Offline soak prohibits external connections')


def connect(self, address):
    local_only(address)
    return _original_connect(self, address)


def connect_ex(self, address):
    local_only(address)
    return _original_connect_ex(self, address)


socket.socket.connect = connect
socket.socket.connect_ex = connect_ex

# Also guard HTTP libraries when an optional native event loop bypasses Python's
# socket.connect method. Fixtures need no external HTTP requests.
import httpx
from urllib.parse import urlparse
_original_http_request = httpx.Client.request
_original_async_http_request = httpx.AsyncClient.request
sentinel_capture = None


def http_request(self, method, url, *args, **kwargs):
    local_only((urlparse(str(self.base_url.join(str(url)))).hostname, 0))
    return _original_http_request(self, method, url, *args, **kwargs)


async def async_http_request(self, method, url, *args, **kwargs):
    host = urlparse(str(self.base_url.join(str(url)))).hostname
    if not (sentinel_capture is not None and self._transport is sentinel_capture.transport
            and host == 'pro-api.coingecko.com'):
        local_only((host, 0))
    return await _original_async_http_request(self, method, url, *args, **kwargs)


httpx.Client.request = http_request
httpx.AsyncClient.request = async_http_request
METRICS = {'scans_completed': 0, 'lifecycle_completed': 0, 'errors': 0,
           'max_event_loop_lag_seconds': 0.0, 'queries': {}}
METRIC_LOCK = threading.Lock()


def note_query(sql, seconds):
    # Statements only: bound values, recipients and result rows are never logged.
    sql = re.sub(r"'[^']*'", '?', ' '.join(sql.split()))
    with METRIC_LOCK:
        q = METRICS['queries'].setdefault(sql, {'count': 0, 'seconds': 0.0, 'max_seconds': 0.0})
        q['count'] += 1
        q['seconds'] += seconds
        q['max_seconds'] = max(q['max_seconds'], seconds)


class MeasuredCursor(sqlite3.Cursor):
    def execute(self, sql, parameters=()):
        self.measured_sql = sql
        start = time.monotonic()
        try:
            return super().execute(sql, parameters)
        finally:
            note_query(sql, time.monotonic() - start)

    def fetchall(self):
        start = time.monotonic()
        try:
            return super().fetchall()
        finally:
            note_query(self.measured_sql + ' /* fetchall */', time.monotonic() - start)


class MeasuredConnection(sqlite3.Connection):
    def execute(self, sql, parameters=()):
        return self.cursor(MeasuredCursor).execute(sql, parameters)


if os.environ.get('SOAK_LOCK_TRACE') == 'true':
    # Installed beneath the query metrics so both compose on one connection class.
    import importlib.util
    _spec = importlib.util.spec_from_file_location('soak_sqlite_lock_trace', Path(__file__).resolve().parent / 'sqlite_lock_trace.py')
    sqlite_lock_trace = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sqlite_lock_trace)
    sqlite_lock_trace.install(OUTPUT / 'sqlite-locks.jsonl', 'api')
else:
    sqlite_lock_trace = None
_original_sqlite_connect = sqlite3.connect


def measured_connect(*args, **kwargs):
    kwargs.setdefault('factory', MeasuredConnection)
    return _original_sqlite_connect(*args, **kwargs)


sqlite3.connect = measured_connect
import pandas as pd
from app.services.candle_provenance import prepare_candle_provenance
from app.exchanges.base import HistoricalDataUnavailable


class StoredExchange:
    def __init__(self, candles):
        self.frames = {}
        self.requests = 0
        for path in sorted(candles.glob('*_4h.json')):
            data = json.loads(path.read_text())
            raw = data['candles']
            if not raw:
                continue
            records = []
            for bar in raw:
                if 't' in bar:
                    records.append({'timestamp': pd.to_datetime(bar['t'], unit='ms', utc=True),
                                    **{k: float(bar[v]) for k, v in [('open', 'o'), ('high', 'h'), ('low', 'l'), ('close', 'c'), ('volume', 'v')]},
                                    'complete': True})
                else:
                    records.append({**bar, 'timestamp': pd.to_datetime(bar['timestamp'], utc=True), 'complete': True})
            df = pd.DataFrame(records).sort_values('timestamp').drop_duplicates('timestamp')
            df.attrs.update(requested_at=data.get('requested_end'), fetched_at=data.get('fetched_at'), timeframe='4h',
                source_snapshot={'provider':'hyperliquid', 'capture':'stored-offline-candles', 'candles':raw})
            prepare_candle_provenance(df)
            self.frames[data.get('symbol', path.stem.rsplit('_', 1)[0])] = df
        if len(self.frames) < 45:
            raise ValueError('Soak requires at least 45 stored crypto markets')

    async def get_markets(self):
        await asyncio.sleep(0.002)
        # Fixed equal liquid volumes exercise the full real rotating scan window.
        # These are load inputs, never historical liquidity/performance evidence.
        return [{'symbol': name, 'active': True, 'perpVolume24h': 1_000_000, 'volume': 1_000_000} for name in self.frames]

    async def get_candles(self, symbol, timeframe, limit):
        await asyncio.sleep(0.002)
        self.requests += 1
        if symbol not in self.frames:
            raise HistoricalDataUnavailable("MARKET_ABSENT_FROM_CAPTURE")
        df = self.frames[symbol]
        if timeframe != '4h':
            # Higher/intrabar fixtures must exist or fail explicitly. No fabricated prices.
            if timeframe == '1d':
                df = df.set_index('timestamp').resample('1D').agg({'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'}).dropna().reset_index()
                df['complete'] = True
            else:
                raise ValueError('Stored fixture does not contain requested timeframe')
        result = df.tail(limit).copy()
        result.attrs.update(timeframe=timeframe)
        return result


exchange = StoredExchange(Path(os.environ['SOAK_CANDLES']))
from app.exchanges import factory
from app.services import market_data, scanner, crypto_lifecycle
from app.services import tracking_funding
from app import main
factory.get_exchange = lambda _: exchange
market_data.get_exchange = lambda _: exchange

if os.environ.get('SOAK_SENTINEL_FIXTURES'):
    from scripts.crypto_soak_sentinel import CapturedCoinGecko
    from app.sentinel import provider, service as sentinel_service
    sentinel_capture = CapturedCoinGecko(os.environ['SOAK_SENTINEL_FIXTURES'])
    original_client_init = provider.CoinGeckoClient.__init__

    def captured_client_init(self, settings, store, transport=None):
        original_client_init(self, settings, store, transport=sentinel_capture.transport)

    provider.CoinGeckoClient.__init__ = captured_client_init
    original_refresh = sentinel_service.SentinelService.refresh

    async def captured_refresh(self):
        await original_refresh(self)
        snapshot = await self.snapshot()
        coverage = snapshot.get('coverage', {})
        with METRIC_LOCK:
            METRICS['sentinel_error'] = self.error
            METRICS['sentinel_cycles_completed'] = int(not self.error and bool(coverage)
                and coverage.get('market_tokens_checked', 0) == coverage.get('catalog_tokens', -1))
            METRICS['sentinel_catalog_assets'] = coverage.get('catalog_tokens', 0)
            METRICS['sentinel_asset_mint'] = next((a['mint'] for a in snapshot['assets']
                if (a.get('volume_24h_usd') or 0) >= self.settings.sentinel_min_volume_usd), None)

    sentinel_service.SentinelService.refresh = captured_refresh


class StoredForex:
    def __init__(self, path):
        snapshots = json.loads(Path(path).read_text())
        self.charts = {(row['symbol'], row['timeframe']): row for key in ('forex','forex_higher') for row in snapshots[key]}

    async def completed_candles(self, pair, timeframe, limit=240):
        row = self.charts[(pair.pair, timeframe)]
        bars = [bar for bar in row['candles'] if bar.get('complete', True)]
        frame = pd.DataFrame(bars)
        frame['timestamp'] = pd.to_datetime(frame['timestamp'], utc=True)
        return frame.tail(limit).copy()

    async def live_candle(self, pair, timeframe, **kwargs):
        rows = self.charts[(pair.pair, timeframe)]['candles']
        forming = [bar for bar in rows if not bar.get('complete', True)]
        if not forming:
            return None
        return {key: value for key, value in forming[-1].items() if key != 'complete'}


if os.environ.get('SOAK_AGENT_FOREX_FIXTURES'):
    from app.routes import forex as forex_routes
    stored_forex = StoredForex(os.environ['SOAK_AGENT_FOREX_FIXTURES'])
    forex_routes.get_forex_market_data_service = lambda: stored_forex


async def no_external_funding(*_args, **_kwargs):
    # Keep accounting code unchanged; unavailable fixture stays unknown.
    return None


async def no_forex_startup():
    return None


tracking_funding.fetch_rates = no_external_funding
main.verify_oanda_startup = no_forex_startup
if os.environ.get('SOAK_FOREX_WORKER') != 'true':
    main.start_forex_worker = lambda: None
# Otherwise the real Forex worker runs with production timing; its provider calls
# fail closed against the socket guard, but its scan/lifecycle storage still runs.
# No bot, executor or subscription loop is started by this runner.


def monitor_job(function, kind):
    async def wrapped(*args, **kwargs):
        started = time.monotonic()
        try:
            result = await function(*args, **kwargs)
            with METRIC_LOCK:
                METRICS[kind + '_completed'] += 1
                METRICS[kind + '_last_seconds'] = time.monotonic() - started
                if kind == 'lifecycle':
                    METRICS['max_lifecycle_checked'] = max(METRICS.get('max_lifecycle_checked', 0), result.get('checked', 0))
                METRICS[kind + '_last_result'] = (result.get('scan_stats', {}) if kind == 'scans' else result)
            return result
        except Exception:
            with METRIC_LOCK:
                METRICS['errors'] += 1
            raise
    return wrapped


scanner.run_scan = monitor_job(scanner.run_scan, 'scans')
crypto_lifecycle.check_trade_outcomes = monitor_job(crypto_lifecycle.check_trade_outcomes, 'lifecycle')


async def heartbeat():
    previous = time.monotonic()
    last_write = 0
    while True:
        await asyncio.sleep(0.05)
        now = time.monotonic()
        with METRIC_LOCK:
            METRICS['max_event_loop_lag_seconds'] = max(METRICS['max_event_loop_lag_seconds'], now - previous - 0.05)
            if now - last_write >= 1:
                data = dict(METRICS)
                data['queries'] = sorted((dict(sql=k, **v) for k, v in METRICS['queries'].items()), key=lambda q: q['seconds'], reverse=True)[:12]
                if sqlite_lock_trace is not None:
                    data['sqlite_locks'] = dict(sqlite_lock_trace.SUMMARY)
                data['stored_markets'] = len(exchange.frames)
                data['candle_requests'] = exchange.requests
                usage = resource.getrusage(resource.RUSAGE_SELF)
                data['peak_rss_bytes'] = usage.ru_maxrss * (1 if sys.platform == 'darwin' else 1024)
                data['process_cpu_seconds'] = usage.ru_utime + usage.ru_stime
                if sentinel_capture is not None:
                    data['sentinel_capture'] = {'sha256':sentinel_capture.digest,
                        'responses':len(sentinel_capture.responses), 'requests':sentinel_capture.requests,
                        'unavailable_requests':sentinel_capture.misses, 'mode':'captured-real-responses'}
                (OUTPUT / 'runtime.json').write_text(json.dumps(data, indent=2, default=str))
                last_write = now
        previous = now


@main.app.on_event('startup')
async def monitor_startup():
    # Candidate startup already migrated this LOCAL copy. Preserve an existing
    # production cutoff; activate a new schema locally only when it was absent.
    from app.utils.database import get_connection
    from datetime import datetime, UTC
    with get_connection() as c:
        if os.environ['SOAK_OUTCOMES'] == 'on':
            c.execute('UPDATE telegram_dispatch_config SET outcome_started_at=COALESCE(outcome_started_at,?) WHERE id=1', (datetime.now(UTC).isoformat(),))
        else:
            c.execute('UPDATE telegram_dispatch_config SET outcome_started_at=NULL WHERE id=1')
    asyncio.create_task(heartbeat())


if __name__ == '__main__':
    logging.basicConfig(level=logging.WARNING)
    prof = cProfile.Profile() if os.environ.get('SOAK_PROFILE') == 'true' else None
    def dump(*_):
        if prof:
            prof.dump_stats(OUTPUT / 'main-thread.pstats')
        faulthandler.dump_traceback()
    signal.signal(signal.SIGUSR1, dump)
    if prof:
        faulthandler.dump_traceback_later(30, repeat=True)
        prof.enable()
    import uvicorn
    try:
        uvicorn.run(main.app, host='127.0.0.1', port=int(os.environ['SOAK_PORT']), log_level='warning', access_log=False)
    finally:
        dump()
