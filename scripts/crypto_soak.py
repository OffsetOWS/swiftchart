"""Offline release gate: real API + copied DB + stored markets, 15-minute minimum."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
import resource
import secrets
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.crypto_soak_gate import source_identity, validate


def run(args):
    source = args.database.resolve()
    identity = source_identity(args.code_root.resolve())
    if not args.diagnose:
        dirty = subprocess.check_output(['git', '-C', str(args.code_root), 'status', '--porcelain'], text=True)
        if dirty.strip():
            raise ValueError('Commit the candidate before the release soak; the source must remain clean')
    output = args.output.resolve()
    if not source.is_file() or output.exists():
        raise ValueError('Require an existing frozen database and a NEW private output directory')
    if not args.diagnose and args.seconds < 900:
        raise ValueError('Release soak must run for at least 900 seconds')
    if str(output).startswith(str(ROOT) + os.sep) and 'analysis_outputs' not in output.parts:
        raise ValueError('Keep private soak output outside source directories')
    output.mkdir(parents=True, mode=0o700)
    os.umask(0o077)
    database = output / 'runtime.private.db'
    shutil.copyfile(source, database)
    with sqlite3.connect(database) as c:
        sizes = {table: c.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] for table in ('trade_ideas', 'signal_reviews', 'tracking_corrections')}
        if sizes['trade_ideas'] < args.min_trades or sizes['signal_reviews'] < args.min_reviews:
            raise ValueError('Database is below production-size release-gate thresholds')
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        initial_evaluations = c.execute('SELECT COUNT(*) FROM score_evaluations').fetchone()[0] if 'score_evaluations' in tables else 0
        initial_snapshots = c.execute('SELECT COUNT(*) FROM score_market_snapshots').fetchone()[0] if 'score_market_snapshots' in tables else 0
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
    env = {k: os.environ[k] for k in ('PATH', 'LANG', 'LC_ALL', 'SYSTEMROOT') if k in os.environ}
    if args.diagnose:
        # Diagnostic fault injection (e.g. slow fsync) only; a release gate never inherits it.
        env.update({k: os.environ[k] for k in ('LD_PRELOAD', 'SLOW_FSYNC_MS') if k in os.environ})
    elif os.environ.get('LD_PRELOAD') or os.environ.get('SLOW_FSYNC_MS'):
        raise ValueError('Release soak refuses fault-injection environment')
    env.update(PYTHONDONTWRITEBYTECODE='1', DATABASE_URL='sqlite:///' + str(database), ENVIRONMENT='offline-soak',
               CRYPTO_SCORE_ARCHIVE_ENABLED=str(args.archive == 'on').lower(), FOREX_SCANNER_ENABLED='false',
               VARIATIONAL_ENABLED='false', GENLAYER_ENABLED='false', EXECUTION_AUTOTRADE_ENABLED='false',
               HYPERLIQUID_CANDLE_REQUEST_DELAY_SECONDS='0', API_RATE_LIMIT_PER_MINUTE='100000',
               SCANNER_RATE_LIMIT_PER_MINUTE='100000', SOAK_CODE_ROOT=str(args.code_root.resolve()), SOAK_OUTPUT=str(output), SOAK_CANDLES=str(args.candles.resolve()),
               SOAK_PROFILE=str(args.profile).lower(), SOAK_PORT=str(port), SOAK_OUTCOMES=args.outcomes)
    if getattr(args, 'forex_worker', False):
        if not args.diagnose:
            raise ValueError('The Forex worker replay has no captured provider data; diagnostics only')
        env.update(FOREX_SCANNER_ENABLED='true', SOAK_FOREX_WORKER='true')
    token = secrets.token_urlsafe(32)
    env['AGENT_INTERNAL_API_TOKEN'] = token
    if getattr(args, 'agent_forex_fixtures', None):
        env['SOAK_AGENT_FOREX_FIXTURES'] = str(args.agent_forex_fixtures.resolve())
    sentinel_enabled = bool(getattr(args, 'sentinel_fixtures', None))
    if sentinel_enabled:
        env.update(SENTINEL_ENABLED='true', SENTINEL_ADMISSION_ENABLED='false',
                   SENTINEL_DATABASE=str(output / 'sentinel.private.db'),
                   COINGECKO_API_KEY='offline-capture-only',
                   SOAK_SENTINEL_FIXTURES=str(args.sentinel_fixtures.resolve()))
    bot_root = getattr(args, 'bot_writer_root', None)
    bot_writer = None
    bot_logs = None
    if bot_root is not None or getattr(args, 'lock_trace', False):
        env['SOAK_LOCK_TRACE'] = 'true'
    if bot_root is not None:
        # The production bot is already running when an API-only cutover starts the
        # new API, so the concurrent writer starts first and stays up throughout.
        bot_env = {k: env[k] for k in ('PATH', 'LANG', 'LC_ALL', 'SYSTEMROOT', 'PYTHONDONTWRITEBYTECODE', 'DATABASE_URL', 'ENVIRONMENT', 'LD_PRELOAD', 'SLOW_FSYNC_MS') if k in env}
        bot_env.update(BOT_WRITER_CODE_ROOT=str(bot_root.resolve()), SOAK_OUTPUT=str(output),
                       BOT_STATE_PATH=str(output / 'bot-state.private.json'), TELEGRAM_ALERT_CHAT_IDS=args.bot_writer_chat_ids,
                       FOREX_SCANNER_ENABLED='false', EXECUTION_AUTOTRADE_ENABLED='false')
        bot_logs = open(output / 'bot-writer.private.log', 'w')
        bot_writer = subprocess.Popen([sys.executable, str(ROOT / 'scripts/crypto_soak_bot_writer.py')], cwd=output, env=bot_env, stdout=bot_logs, stderr=bot_logs)
        writer_deadline = time.monotonic() + 60
        while True:
            try:
                if json.loads((output / 'bot-writer.json').read_text()).get('crypto_polls', 0) >= 1:
                    break
            except (FileNotFoundError, ValueError):
                pass
            if bot_writer.poll() is not None or time.monotonic() > writer_deadline:
                bot_writer.kill()
                raise RuntimeError('Concurrent bot writer did not start; inspect private log')
            time.sleep(0.2)
    logs = open(output / 'runtime.private.log', 'w')
    cpu_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    process = subprocess.Popen([sys.executable, str(ROOT / 'scripts/crypto_soak_runtime.py')], cwd=output, env=env, stdout=logs, stderr=logs)
    observed = []
    failures = []
    started = None
    elapsed = 0
    api_probes = []
    probe_pool = ThreadPoolExecutor(max_workers=3)
    pending_probes = []
    agent_pool = ThreadPoolExecutor(max_workers=1)
    agent_future = None
    agent_load = None
    sentinel_detail_probed = False
    def api_probe(path, timeout):
        t = time.monotonic()
        try:
            with urlopen(f'http://127.0.0.1:{port}' + path, timeout=timeout) as response:
                assert response.status == 200
                # Consume but never retain or print private response contents.
                json.load(response)
            return {'endpoint': path.split('?')[0], 'ok': True, 'seconds': time.monotonic()-t}
        except Exception as exc:
            return {'endpoint': path.split('?')[0], 'ok': False, 'reason': type(exc).__name__, 'seconds': time.monotonic()-t}
    try:
        ready_deadline = time.monotonic() + 90
        while time.monotonic() < ready_deadline:
            if process.poll() is not None:
                raise RuntimeError('Isolated API exited before readiness; inspect private log')
            try:
                with urlopen(f'http://127.0.0.1:{port}/health', timeout=1) as r:
                    if r.status == 200:
                        started = time.monotonic(); break
            except Exception:
                time.sleep(0.2)
        if started is None:
            raise RuntimeError('Isolated API did not become ready')
        print(json.dumps({'ready': True, 'archive': args.archive, 'outcomes': args.outcomes, 'database_rows': sizes}), flush=True)
        if getattr(args, 'agent_questions', 0):
            import importlib.util
            spec = importlib.util.spec_from_file_location('swiftchart_agent_soak_load', ROOT / 'agent/soak_load.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            agent_future = agent_pool.submit(module.run_load, f'http://127.0.0.1:{port}', token, output, args.agent_questions)
        next_probe = started
        next_api_probe = started
        next_stats_probe = started + 15
        while time.monotonic() - started < args.seconds:
            if process.poll() is not None:
                failures.append({'reason': 'api-exited'}); break
            if bot_writer is not None and bot_writer.poll() is not None:
                failures.append({'reason': 'bot-writer-exited'}); break
            t = time.monotonic()
            try:
                with urlopen(f'http://127.0.0.1:{port}/health', timeout=args.max_latency) as r:
                    assert r.status == 200
                elapsed = time.monotonic() - t
                observed.append(elapsed)
                if elapsed > args.max_latency:
                    failures.append({'reason': 'health-slow', 'at_seconds': t-started})
            except Exception as e:
                failures.append({'reason': type(e).__name__, 'at_seconds': t-started})
            if (not args.diagnose or args.api_diagnostics) and t >= next_api_probe:
                paths = ['/api/top-ideas?exchange=hyperliquid&timeframe=4h', '/api/active-crypto-trades', '/api/trade-history?limit=20']
                if sentinel_enabled:
                    paths.extend(['/api/sentinel/universe', '/api/sentinel/search?q=SOL'])
                    runtime_path = output / 'runtime.json'
                    try:
                        current_runtime = json.loads(runtime_path.read_text())
                    except (FileNotFoundError, ValueError):
                        current_runtime = {}
                    mint = current_runtime.get('sentinel_asset_mint')
                    if mint and not sentinel_detail_probed:
                        paths.append('/api/sentinel/assets/' + mint)
                        sentinel_detail_probed = True
                for path in paths:
                    pending_probes.append(probe_pool.submit(api_probe, path, args.max_latency))
                next_api_probe = t + 10
            if (not args.diagnose or args.api_diagnostics) and t >= next_stats_probe:
                pending_probes.append(probe_pool.submit(api_probe, '/api/trade-stats', 30))
                next_stats_probe = t + 120
            for job in list(pending_probes):
                if job.done():
                    api_probes.append(job.result()); pending_probes.remove(job)
            next_probe += args.probe_interval
            time.sleep(max(0, next_probe-time.monotonic()))
        elapsed = time.monotonic() - started
        for job in pending_probes:
            api_probes.append(job.result())
        if agent_future is not None:
            try:
                agent_load = agent_future.result(timeout=1)
                if not agent_load.get('passed') or agent_load.get('answered') != args.agent_questions:
                    failures.append({'reason': 'agent-questions-failed'})
            except Exception as exc:
                agent_load = {'passed': False, 'error_type': type(exc).__name__}
                failures.append({'reason': 'agent-load-failed'})
        process.send_signal(signal.SIGUSR1)
        time.sleep(0.1)
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait()
        logs.close()
        if bot_writer is not None:
            bot_writer.terminate()
            try:
                bot_writer.wait(timeout=5)
            except subprocess.TimeoutExpired:
                bot_writer.kill(); bot_writer.wait()
            bot_logs.close()
        agent_pool.shutdown(wait=True, cancel_futures=True)
        probe_pool.shutdown(wait=True, cancel_futures=True)
    runtime = json.loads((output/'runtime.json').read_text()) if (output/'runtime.json').exists() else {}
    if runtime.get('scans_completed', 0) < 1 or runtime.get('lifecycle_completed', 0) < 1:
        failures.append({'reason': 'full-scan-and-lifecycle-not-completed'})
    if runtime.get('errors') or runtime.get('lifecycle_last_result', {}).get('errors'):
        failures.append({'reason': 'workload-errors'})
    if runtime.get('max_event_loop_lag_seconds', 0) > args.max_latency:
        failures.append({'reason': 'event-loop-lag'})
    bot_writer_report = None
    if bot_root is not None:
        try:
            stats = json.loads((output / 'bot-writer.json').read_text())
        except (FileNotFoundError, ValueError):
            stats = {}
        try:
            bot_commit = subprocess.check_output(['git', '-C', str(bot_root), 'rev-parse', 'HEAD'], text=True).strip()
        except (OSError, subprocess.CalledProcessError):
            bot_commit = None
        bot_writer_report = {'code_commit': bot_commit, 'stats': stats, 'chat_ids': len(args.bot_writer_chat_ids.split(','))}
        if not stats or stats.get('crypto_polls', 0) < 1:
            failures.append({'reason': 'bot-writer-not-exercised'})
        if stats.get('loop_failures', 0) or stats.get('lock_failures', 0):
            failures.append({'reason': 'bot-writer-failures'})
    lock_trace = None
    if env.get('SOAK_LOCK_TRACE') == 'true':
        from scripts.sqlite_lock_trace import summarize
        lock_trace = summarize(output / 'sqlite-locks.jsonl')
        # A failed write is a failure even when application code logs and continues.
        if lock_trace['busy']:
            failures.append({'reason': 'sqlite-busy-failures'})
    if source_identity(args.code_root.resolve()) != identity:
        failures.append({'reason': 'source-changed-during-soak'})
    if not args.diagnose and subprocess.check_output(['git', '-C', str(args.code_root), 'status', '--porcelain'], text=True).strip():
        failures.append({'reason': 'source-dirty-after-soak'})
    with sqlite3.connect(database) as c:
        new_evaluations = c.execute('SELECT COUNT(*) FROM score_evaluations').fetchone()[0] - initial_evaluations
        new_snapshots = c.execute('SELECT COUNT(*) FROM score_market_snapshots').fetchone()[0] - initial_snapshots
    cpu_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu_seconds = cpu_after.ru_utime + cpu_after.ru_stime - cpu_before.ru_utime - cpu_before.ru_stime
    api_failures = [row for row in api_probes if not row['ok']]
    sha = identity[0]
    report = {'bot_writer': bot_writer_report, 'sqlite_lock_trace': lock_trace, 'sentinel_enabled':sentinel_enabled, 'agent_load': agent_load, 'completed_at': datetime.now(UTC).isoformat(), 'source_commit': sha,
              'release_gate': not args.diagnose, 'requested_seconds': args.seconds, 'elapsed_seconds': elapsed, 'source_fingerprint': identity[1], 'cpu_seconds': cpu_seconds,
              'archive': args.archive, 'outcomes': args.outcomes, 'database_rows': sizes,
              'new_score_evaluations': new_evaluations, 'new_market_snapshots': new_snapshots, 'api_probes': api_probes, 'api_probe_failures': api_failures,
              'health': {'successes': len(observed), 'failures': sum(f['reason'] not in {'full-scan-and-lifecycle-not-completed', 'workload-errors', 'event-loop-lag', 'source-changed-during-soak', 'source-dirty-after-soak', 'bot-writer-not-exercised', 'bot-writer-failures', 'sqlite-busy-failures'} for f in failures), 'worst_seconds': max(observed, default=None),
                         'p95_seconds': sorted(observed)[int((len(observed)-1)*.95)] if observed else None},
              'passed': not failures and not api_failures, 'failures': failures, 'runtime': runtime}
    if not args.diagnose:
        try:
            validate(report, identity[0], identity[1])
        except (ValueError, KeyError) as exc:
            report['passed'] = False
            report['failures'].append({'reason': str(exc)})
    (output/'report.json').write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: v for k, v in report.items() if k not in {'runtime', 'api_probes', 'api_probe_failures', 'failures'}}, indent=2), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--database', type=Path, required=True)
    p.add_argument('--candles', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--code-root', type=Path, default=ROOT)
    p.add_argument('--seconds', type=float, default=900)
    p.add_argument('--agent-forex-fixtures', type=Path, help='Private captured production Forex chart responses')
    p.add_argument('--sentinel-fixtures', type=Path, help='Private CoinGecko capture database; enables Sentinel beta replay with admission off')
    p.add_argument('--agent-questions', type=int, default=0, help='Run concurrent real-agent factual turns against this isolated API')
    p.add_argument('--diagnose', action='store_true', help='Short diagnostic only; never qualifies as a release gate')
    p.add_argument('--api-diagnostics', action='store_true', help='Exercise release HTTP probes during a short diagnostic; never grants release approval')
    p.add_argument('--archive', choices=['on','off'], default='on')
    p.add_argument('--outcomes', choices=['on','off'], default='on')
    p.add_argument('--profile', action='store_true')
    p.add_argument('--bot-writer-root', type=Path, help='Code root of the production bot; runs its dispatch loops concurrently (delivery disabled)')
    p.add_argument('--bot-writer-chat-ids', default='1000,1001,1002,1003,1004,1005', help='Synthetic recipient ids for the delivery-disabled writer')
    p.add_argument('--forex-worker', action='store_true', help='Diagnostics: run the real Forex worker (provider calls blocked) with production startup timing')
    p.add_argument('--lock-trace', action='store_true', help='Trace SQLite write reservations and busy failures in the API')
    p.add_argument('--max-latency', type=float, default=2)
    p.add_argument('--probe-interval', type=float, default=1)
    p.add_argument('--min-trades', type=int, default=40000)
    p.add_argument('--min-reviews', type=int, default=1000000)
    raise SystemExit(run(p.parse_args()))
