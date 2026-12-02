"""Separate SQLite state: cached provider reads, budgets, leases and audit history."""
from contextlib import contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
import time
import uuid


class SentinelStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, expires REAL, payload TEXT);
                CREATE TABLE IF NOT EXISTS budgets (period TEXT PRIMARY KEY, requests INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS lease (id INTEGER PRIMARY KEY CHECK(id=1), token TEXT, expires REAL);
                CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, fetched_at REAL, payload TEXT);
                CREATE TABLE IF NOT EXISTS assets (mint TEXT PRIMARY KEY, payload TEXT);
                CREATE TABLE IF NOT EXISTS qualifications (id INTEGER PRIMARY KEY, mint TEXT, assessed_at REAL, state TEXT, reasons TEXT);
                CREATE INDEX IF NOT EXISTS qualifications_mint ON qualifications(mint, assessed_at);
                CREATE TABLE IF NOT EXISTS observations (pool TEXT, fetched_at REAL, liquidity REAL, volume REAL, PRIMARY KEY(pool, fetched_at));
            """)
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def cached(self, key):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM cache WHERE key=? AND expires>?", (key, time.time())).fetchone()
            return json.loads(row[0]) if row else None

    def cache(self, key, payload, ttl):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (key, time.time()+ttl, json.dumps(payload)))

    def claim_request(self, daily, monthly):
        now = datetime.now(UTC)
        periods = [(now.strftime('day:%Y-%m-%d'), daily), (now.strftime('month:%Y-%m'), monthly)]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for period, limit in periods:
                row = db.execute("SELECT requests FROM budgets WHERE period=?", (period,)).fetchone()
                if row and row[0] >= limit:
                    return False
            for period, _ in periods:
                db.execute("INSERT INTO budgets VALUES (?,1) ON CONFLICT(period) DO UPDATE SET requests=requests+1", (period,))
            return True

    def acquire(self, cooldown):
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("SELECT fetched_at FROM runs ORDER BY id DESC LIMIT 1").fetchone()
            lease = db.execute("SELECT expires FROM lease WHERE id=1").fetchone()
            if (run and now-run[0] < cooldown) or (lease and lease[0] > now):
                return None
            token = uuid.uuid4().hex
            db.execute("INSERT OR REPLACE INTO lease VALUES (1,?,?)", (token, now+3600))
            return token

    def release(self, token):
        with self.connect() as db:
            db.execute("DELETE FROM lease WHERE id=1 AND token=?", (token,))

    def previous_observation(self, pool, before):
        with self.connect() as db:
            row = db.execute("SELECT * FROM observations WHERE pool=? AND fetched_at<=? ORDER BY fetched_at DESC LIMIT 1", (pool, before)).fetchone()
            return dict(row) if row else None

    def save(self, snapshot):
        now = time.time()
        with self.connect() as db:
            for asset in snapshot['assets']:
                previous = db.execute("SELECT payload FROM assets WHERE mint=?", (asset['mint'],)).fetchone()
                old = json.loads(previous[0]) if previous else None
                if old is None or (old['state'], old['qualification_reasons']) != (asset['state'], asset['qualification_reasons']):
                    db.execute("INSERT INTO qualifications(mint,assessed_at,state,reasons) VALUES (?,?,?,?)", (asset['mint'], now, asset['state'], json.dumps(asset['qualification_reasons'])))
                db.execute("INSERT OR REPLACE INTO assets VALUES (?,?)", (asset['mint'], json.dumps(asset)))
                db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?)", (asset['pool_address'], now, asset.get('liquidity_usd'), asset.get('volume_24h_usd')))
            summary = {k:v for k,v in snapshot.items() if k != 'assets'}
            db.execute("INSERT INTO runs(fetched_at,payload) VALUES (?,?)", (now, json.dumps(summary)))
            # Cache and raw observations are bounded; qualification transitions remain durable.
            db.execute("DELETE FROM cache WHERE expires<?", (now-86400,))
            db.execute("DELETE FROM observations WHERE fetched_at<?", (now-30*86400,))
            db.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 200)")

    def snapshot(self):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM runs ORDER BY id DESC LIMIT 1").fetchone()
            summary = json.loads(row[0]) if row else {}
            summary['assets'] = [json.loads(row[0]) for row in db.execute("SELECT payload FROM assets ORDER BY mint")]
            return summary

    def history(self, mint):
        with self.connect() as db:
            return [dict(row) | {'reasons':json.loads(row['reasons'])} for row in db.execute("SELECT assessed_at,state,reasons FROM qualifications WHERE mint=? ORDER BY id DESC LIMIT 30", (mint,))]
