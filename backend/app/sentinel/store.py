"""Separate SQLite state: cached provider reads, budgets, leases and audit history."""
from contextlib import contextmanager
import copy
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
import threading
import time
import uuid


class SentinelStore:
    def __init__(self, path):
        self.path = Path(path)
        self._cache_lock = threading.Lock()
        self._summary_cache = None
        self._catalog_cache = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        self.path.chmod(0o600)
        with self.connect() as db:
            # Readers must not block provider-cache commits while decoding the
            # full Solana catalog. This is the separate Sentinel database only.
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, expires REAL, payload TEXT);
                CREATE TABLE IF NOT EXISTS budgets (period TEXT PRIMARY KEY, requests INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS lease (id INTEGER PRIMARY KEY CHECK(id=1), token TEXT, expires REAL);
                CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, fetched_at REAL, payload TEXT);
                CREATE TABLE IF NOT EXISTS assets (mint TEXT PRIMARY KEY, payload TEXT);
                CREATE TABLE IF NOT EXISTS market_assets (mint TEXT PRIMARY KEY, payload TEXT);
                DROP TRIGGER IF EXISTS sentinel_market_insert;
                DROP TRIGGER IF EXISTS sentinel_market_update;
                CREATE TRIGGER sentinel_market_insert AFTER INSERT ON assets BEGIN
                    INSERT OR REPLACE INTO market_assets VALUES (NEW.mint,
                        json_remove(NEW.payload,'$.candles','$.security','$.pool_prices','$.market_research','$.shadow_analysis','$.shadow_qualified','$.shadow_tier','$.candle_issues'));
                END;
                CREATE TRIGGER sentinel_market_update AFTER UPDATE ON assets BEGIN
                    DELETE FROM market_assets WHERE mint=OLD.mint;
                    INSERT OR REPLACE INTO market_assets VALUES (NEW.mint,
                        json_remove(NEW.payload,'$.candles','$.security','$.pool_prices','$.market_research','$.shadow_analysis','$.shadow_qualified','$.shadow_tier','$.candle_issues'));
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_market_delete AFTER DELETE ON assets BEGIN
                    DELETE FROM market_assets WHERE mint=OLD.mint;
                END;
                CREATE TABLE IF NOT EXISTS catalog (mint TEXT PRIMARY KEY, payload TEXT);
                CREATE TABLE IF NOT EXISTS qualifications (id INTEGER PRIMARY KEY, mint TEXT, assessed_at REAL, state TEXT, reasons TEXT);
                CREATE INDEX IF NOT EXISTS qualifications_mint ON qualifications(mint, assessed_at);
                CREATE TABLE IF NOT EXISTS observations (pool TEXT, fetched_at REAL, liquidity REAL, volume REAL, PRIMARY KEY(pool, fetched_at));
                CREATE TABLE IF NOT EXISTS shadow_evaluations (id INTEGER PRIMARY KEY, run_at REAL NOT NULL, mint TEXT NOT NULL, symbol TEXT, tier TEXT, ready_count INTEGER NOT NULL, developing_count INTEGER NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS shadow_evaluations_run ON shadow_evaluations(run_at DESC, mint);
                CREATE TABLE IF NOT EXISTS snapshot_version (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL);
                INSERT OR IGNORE INTO snapshot_version VALUES (1, 0);
                CREATE TRIGGER IF NOT EXISTS sentinel_version_assets_insert AFTER INSERT ON assets BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_assets_update AFTER UPDATE ON assets BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_assets_delete AFTER DELETE ON assets BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_catalog_insert AFTER INSERT ON catalog BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_catalog_update AFTER UPDATE ON catalog BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_catalog_delete AFTER DELETE ON catalog BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_runs_insert AFTER INSERT ON runs BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_runs_update AFTER UPDATE ON runs BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
                CREATE TRIGGER IF NOT EXISTS sentinel_version_runs_delete AFTER DELETE ON runs BEGIN
                    UPDATE snapshot_version SET version = version + 1 WHERE id = 1;
                END;
            """)
            # Backfill an older Sentinel database once. Triggers keep this
            # derived projection atomic with raw evidence, including on rollback.
            db.execute("""INSERT INTO market_assets SELECT mint,
                json_remove(payload,'$.candles','$.security','$.pool_prices','$.market_research','$.shadow_analysis','$.shadow_qualified','$.shadow_tier','$.candle_issues')
                FROM assets WHERE mint NOT IN (SELECT mint FROM market_assets)""")
            db.execute("""UPDATE market_assets SET payload = json_remove(payload,'$.shadow_analysis','$.shadow_qualified','$.shadow_tier','$.candle_issues')
                WHERE json_type(payload,'$.shadow_analysis') IS NOT NULL
                   OR json_type(payload,'$.shadow_qualified') IS NOT NULL
                   OR json_type(payload,'$.shadow_tier') IS NOT NULL
                   OR json_type(payload,'$.candle_issues') IS NOT NULL""")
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

    def acquire(self, cooldown, scope=None):
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("SELECT fetched_at,payload FROM runs ORDER BY id DESC LIMIT 1").fetchone()
            lease = db.execute("SELECT expires FROM lease WHERE id=1").fetchone()
            same_scope = run and (scope is None or json.loads(run[1]).get('coverage', {}).get('source') == scope)
            if (same_scope and now-run[0] < cooldown) or (lease and lease[0] > now):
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
                if asset.get('pool_address'):
                    db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?)", (asset['pool_address'], now, asset.get('liquidity_usd'), asset.get('volume_24h_usd')))
            summary = {k:v for k,v in snapshot.items() if k not in ('assets', 'shadow_records')}
            db.execute("INSERT INTO runs(fetched_at,payload) VALUES (?,?)", (now, json.dumps(summary)))
            for record in snapshot.get('shadow_records', ()):
                db.execute(
                    "INSERT INTO shadow_evaluations(run_at,mint,symbol,tier,ready_count,developing_count,payload) VALUES (?,?,?,?,?,?,?)",
                    (now, record['mint'], record.get('symbol'), record.get('tier'), record.get('ready_count', 0),
                     record.get('developing_count', 0), json.dumps(record)),
                )
            # Cache and raw observations are bounded; qualification transitions remain durable.
            db.execute("DELETE FROM cache WHERE expires<?", (now-86400,))
            db.execute("DELETE FROM observations WHERE fetched_at<?", (now-30*86400,))
            db.execute("DELETE FROM shadow_evaluations WHERE run_at<?", (now-30*86400,))
            db.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 200)")

    def snapshot(self, summary_only=False):
        if summary_only:
            with self.connect() as db:
                version = db.execute("SELECT version FROM snapshot_version WHERE id=1").fetchone()[0]
                with self._cache_lock:
                    cached = self._summary_cache
                if cached is not None and cached[0] == version:
                    _, base_summary, base_assets = cached
                    result = copy.deepcopy(base_summary)
                    result['assets'] = [dict(asset) for asset in base_assets]
                    return result
                db.execute('BEGIN')
                version = db.execute("SELECT version FROM snapshot_version WHERE id=1").fetchone()[0]
                row = db.execute("SELECT payload FROM runs ORDER BY id DESC LIMIT 1").fetchone()
                assets = db.execute("""SELECT json_group_array(json(payload)) FROM (
                    SELECT payload FROM market_assets
                    WHERE NOT EXISTS (SELECT 1 FROM catalog)
                       OR mint IN (SELECT mint FROM catalog) ORDER BY mint)""").fetchone()[0]
            summary = json.loads(row[0]) if row else {}
            parsed_assets = json.loads(assets)
            with self._cache_lock:
                self._summary_cache = (version, copy.deepcopy(summary), [dict(asset) for asset in parsed_assets])
            summary['assets'] = parsed_assets
            return summary
        with self.connect() as db:
            db.execute('BEGIN')
            row = db.execute("SELECT payload FROM runs ORDER BY id DESC LIMIT 1").fetchone()
            # Fetch one JSON document: thousands of cursor steps repeatedly
            # contend for the GIL with the crypto scanner's worker threads.
            # SQLite builds this unchanged, ordered result without holding it.
            assets = db.execute("""SELECT json_group_array(json(payload)) FROM (
                SELECT payload FROM assets
                WHERE NOT EXISTS (SELECT 1 FROM catalog)
                   OR mint IN (SELECT mint FROM catalog) ORDER BY mint)""").fetchone()[0]
        summary = json.loads(row[0]) if row else {}
        summary['assets'] = json.loads(assets)
        return summary

    def technical_schedule(self):
        """Read refresh scheduling evidence without loading candles/research."""
        with self.connect() as db:
            return dict(db.execute("SELECT mint,COALESCE(json_extract(payload,'$.technical_checked_at'),0) FROM assets"))

    def previous_assessments(self):
        """Load only previously candle-assessed assets for freshness-bounded preservation."""
        with self.connect() as db:
            rows = db.execute("SELECT mint, payload FROM assets WHERE COALESCE(json_extract(payload,'$.technical_checked_at'),0) > 0")
            return {mint: json.loads(payload) for mint, payload in rows}

    def shadow_evaluations(self, limit=50):
        """Internal read-only view of recent shadow technical evaluations."""
        with self.connect() as db:
            rows = db.execute("SELECT run_at, payload FROM shadow_evaluations ORDER BY id DESC LIMIT ?", (limit,))
            return [json.loads(payload) | {'run_at': run_at} for run_at, payload in rows]

    def history(self, mint):
        with self.connect() as db:
            rows = db.execute("""SELECT q.assessed_at,q.state,q.reasons,
                (SELECT p.state FROM qualifications p WHERE p.mint=q.mint AND p.id<q.id ORDER BY p.id DESC LIMIT 1) previous_state
                FROM qualifications q WHERE q.mint=? ORDER BY q.id DESC LIMIT 30""", (mint,))
            qualified = ('ESTABLISHED','EMERGING')
            output = []
            for row in rows:
                state, previous = row['state'], row['previous_state']
                event = ('discovered' if previous is None else 'promoted' if state in qualified and previous not in qualified
                    else 'suspended' if state == 'EXCLUDED' and previous in qualified
                    else 'returned_to_watchlist' if state == 'WATCHLIST' and previous in qualified
                    else 'assessed')
                output.append({'assessed_at':row['assessed_at'],'state':state,'reasons':json.loads(row['reasons']),'event':event})
            return output

    def replace_catalog(self, entries):
        # Replace only after the complete upstream catalog has validated.
        if not entries:
            raise ValueError('An empty catalog must not replace the current index.')
        with self.connect() as db:
            db.execute('DELETE FROM catalog')
            db.executemany('INSERT INTO catalog VALUES (?,?)', [(entry['mint'], json.dumps(entry)) for entry in entries])

    def search(self, query, limit=50, min_volume=None, excluded_stablecoin_ids=(), *, summary_only=False):
        needle = query.strip().casefold()
        table = 'market_assets' if summary_only else 'assets'
        with self.connect() as db:
            db.execute('BEGIN')
            version = db.execute("SELECT version FROM snapshot_version WHERE id=1").fetchone()[0]
            with self._cache_lock:
                cached = self._catalog_cache
            if cached is not None and cached[0] == version:
                entries = cached[1]
            else:
                entries = json.loads(db.execute('SELECT json_group_array(json(payload)) FROM catalog').fetchone()[0])
                with self._cache_lock:
                    self._catalog_cache = (version, entries)
            matches = [entry for entry in entries if any(needle in str(value).casefold()
                for value in [entry.get('symbol', ''), entry.get('name', ''), entry.get('coingecko_id', ''), *entry.get('coingecko_ids', [])])
                or (len(needle) >= 8 and needle in entry['mint'].casefold())]
            matches.sort(key=lambda entry:(entry['symbol'].casefold() != needle,
                entry['name'].casefold() != needle, entry['name'].casefold(), entry['mint']))
            rows_by_mint = {}
            mints = [entry['mint'] for entry in matches]
            for offset in range(0, len(mints), 500):
                chunk = mints[offset:offset + 500]
                placeholders = ','.join('?' for _ in chunk)
                for mint, payload in db.execute(f'SELECT mint, payload FROM {table} WHERE mint IN ({placeholders})', chunk):
                    rows_by_mint[mint] = payload
        assets = []
        now = time.time()
        from app.sentinel.catalog import catalog_asset
        from app.sentinel.qualification import meets_volume_floor
        from app.sentinel.stablecoins import is_usd_stablecoin
        for entry in matches:
            payload = rows_by_mint.get(entry['mint'])
            current = json.loads(payload) if payload is not None else catalog_asset(entry, now)
            if not is_usd_stablecoin(current, excluded_stablecoin_ids) and (min_volume is None or meets_volume_floor(current, min_volume)):
                assets.append(current)
        return {'assets':assets[:limit], 'total':len(assets), 'catalog_size':len(entries)}

    def stablecoin_ids(self):
        from app.sentinel.stablecoins import CACHE_KEY
        with self.connect() as db:
            row = db.execute('SELECT payload FROM cache WHERE key=?',(CACHE_KEY,)).fetchone()
            value = json.loads(row[0]) if row else []
            return set(value) if isinstance(value,list) and all(isinstance(item,str) for item in value) else set()

    def recent_historical_ready(self, limit=20, days=14, usd_stablecoin_ids=()):
        """Return deduplicated recent historical READY setups with original timestamps."""
        from app.sentinel.classification import classify_sentinel_asset
        now = time.time()
        cutoff = now - days * 86400
        with self.connect() as db:
            rows = db.execute(
                """SELECT run_at, mint, symbol, tier, ready_count, payload
                   FROM shadow_evaluations
                   WHERE ready_count > 0 AND run_at >= ?
                   ORDER BY run_at ASC""",
                (cutoff,),
            ).fetchall()
            if not rows:
                return []
            mints = sorted({row['mint'] for row in rows})
            placeholders = ','.join('?' for _ in mints)
            asset_meta = {}
            for mint, payload in db.execute(
                f'SELECT mint, payload FROM market_assets WHERE mint IN ({placeholders})',
                mints,
            ):
                asset_meta[mint] = json.loads(payload)

        deduped = []
        for row in rows:
            payload = json.loads(row['payload'])
            frames_by_tf = {f.get('timeframe'): f for f in (payload.get('frames') or [])}
            for op in payload.get('ready_opportunities') or ():
                tf = str(op.get('timeframe') or '4h').lower()
                zone = list(op.get('entry_zone') or [])
                if len(zone) != 2 or op.get('stop_loss') is None or op.get('take_profit_1') is None:
                    continue
                merged = False
                for existing in reversed(deduped):
                    if (
                        existing['mint'] == row['mint']
                        and existing['timeframe'] == tf
                        and existing['entry_zone'] == zone
                        and (row['run_at'] - existing['_last_run_at']) <= 86400
                    ):
                        existing['_last_run_at'] = max(existing['_last_run_at'], row['run_at'])
                        existing['observations'] += 1
                        merged = True
                        break
                if merged:
                    continue
                frame = frames_by_tf.get(tf) or {}
                meta = asset_meta.get(row['mint']) or {}
                classification = classify_sentinel_asset(
                    {
                        'mint': row['mint'],
                        'symbol': row['symbol'] or meta.get('symbol'),
                        'name': meta.get('name'),
                        'coingecko_id': meta.get('coingecko_id'),
                        'coingecko_ids': meta.get('coingecko_ids'),
                    },
                    usd_stablecoin_ids,
                )
                step_seconds = 3600 if tf == '1h' else 14400
                is_expired = (now - row['run_at']) >= 12 * step_seconds
                regime = op.get('market_regime') or frame.get('market_regime')
                direction = op.get('direction') or frame.get('direction')
                reason = op.get('reason')
                if not reason:
                    regime_label = str(regime or '').replace('_', ' ').title()
                    setup_label = str(op.get('setup_type') or '').replace('_', ' ').strip()
                    if setup_label and regime_label:
                        reason = f'{setup_label} spot-long setup in {regime_label} regime ({tf.upper()}).'
                    elif regime_label:
                        reason = f'Spot-long setup qualified in {regime_label} regime ({tf.upper()}).'
                    else:
                        reason = f'Spot-long setup passed Sentinel qualification and {tf.upper()} strategy gates.'
                deduped.append({
                    'id': f"{row['mint']}:{tf}:{int(row['run_at'])}",
                    'mint': row['mint'],
                    'symbol': row['symbol'] or meta.get('symbol') or row['mint'][:6],
                    'name': meta.get('name') or row['symbol'] or row['mint'],
                    'logo_url': meta.get('logo_url'),
                    'tier': row['tier'] or meta.get('candidate_tier'),
                    'timeframe': tf,
                    'direction': 'Long',
                    'higher_timeframe_bias': direction,
                    'market_regime': regime,
                    'setup_type': op.get('setup_type'),
                    'entry_zone': zone,
                    'stop_loss': op.get('stop_loss'),
                    'take_profit_1': op.get('take_profit_1'),
                    'take_profit_2': op.get('take_profit_2'),
                    'risk_reward_ratio': op.get('risk_reward_ratio'),
                    'liquidity_usd': payload.get('liquidity_usd') if payload.get('liquidity_usd') is not None else meta.get('liquidity_usd'),
                    'volume_24h_usd': payload.get('volume_24h_usd') if payload.get('volume_24h_usd') is not None else meta.get('volume_24h_usd'),
                    'price_usd': meta.get('price_usd'),
                    'reason': reason,
                    'signal_timestamp': datetime.fromtimestamp(row['run_at'], UTC).isoformat(),
                    'status': 'expired' if is_expired else 'historical',
                    'historical': True,
                    'experimental': True,
                    'observations': 1,
                    '_first_run_at': row['run_at'],
                    '_last_run_at': row['run_at'],
                    **classification,
                })

        deduped.sort(key=lambda item: item['_first_run_at'], reverse=True)
        output = []
        for item in deduped[:limit]:
            item['last_seen_at'] = datetime.fromtimestamp(item.pop('_last_run_at'), UTC).isoformat()
            item.pop('_first_run_at', None)
            output.append(item)
        return output

    def asset(self, mint):
        from app.sentinel.catalog import catalog_asset
        with self.connect() as db:
            entry = db.execute('SELECT payload FROM catalog WHERE mint=?', (mint,)).fetchone()
            row = db.execute('SELECT payload FROM assets WHERE mint=?', (mint,)).fetchone()
            return json.loads(row[0]) if row else catalog_asset(json.loads(entry[0]), time.time()) if entry else None

    def research_metadata(self, asset):
        """Hydrate older snapshots only from an exactly matching verified response.

        Expired transport cache entries are historical evidence, not a fresh read:
        core pool/token metrics must match the saved asset and its timestamp stays
        unchanged. This neither makes requests nor promotes qualification.
        """
        from app.sentinel.catalog import catalog_market_assets
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM cache WHERE key LIKE '/onchain/networks/solana/tokens/multi/%' AND instr(key,?)>0 ORDER BY expires DESC", (asset['mint'],))
            for row in rows:
                payload = json.loads(row[0])
                tokens = [token for token in payload.get('data',[]) if token.get('id') == 'solana_'+asset['mint'] and token.get('attributes',{}).get('address')==asset['mint']]
                if len(tokens) != 1:
                    continue
                included = {entry['id']:entry for entry in payload.get('included',[]) if isinstance(entry,dict) and isinstance(entry.get('id'),str)}
                normalized = catalog_market_assets([{'mint':asset['mint'],'symbol':asset.get('symbol'),'name':asset.get('name')}],tokens,included,asset['fetched_at'])[0]
                if all(normalized.get(key)==asset.get(key) for key in ('pool_address','price_usd','volume_24h_usd','liquidity_usd','market_cap_usd','fdv_usd')):
                    return normalized['market_research']
        return None
