import json
import sqlite3

import httpx
import pytest

from scripts.crypto_soak_sentinel import CapturedCoinGecko
from scripts.crypto_soak_gate import validate
from test_crypto_responsiveness import receipt


def test_offline_capture_keeps_original_values_and_missing_data_unavailable(tmp_path):
    database = tmp_path / 'capture.db'
    payload = {'data':{'attributes':{'ohlcv_list':[[123,1,2,.5,1.5,50]]}}}
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE cache(key TEXT,payload TEXT)')
        db.executemany('INSERT INTO cache VALUES (?,?)', [
            ('/coins/list{"include_platform": "true", "status": "active"}', '[]'),
            ('/onchain/pool{"aggregate": 4, "limit": 261}', json.dumps(payload))])
    before = database.read_bytes()
    capture = CapturedCoinGecko(database)
    with httpx.Client(base_url='https://pro-api.coingecko.com/api/v3', transport=capture.transport) as client:
        assert client.get('/onchain/pool', params={'limit':261,'aggregate':4}).json() == payload
        assert client.get('/not-captured').status_code == 503
    assert capture.requests == 2 and capture.misses == 1
    assert database.read_bytes() == before


def test_sentinel_enabled_receipt_requires_discovery_and_all_research_routes():
    report = receipt() | {'sentinel_enabled':True}
    with pytest.raises(ValueError, match='Sentinel'):
        validate(report, 'candidate', 'fingerprint')
    report['runtime'].update(sentinel_cycles_completed=1, sentinel_catalog_assets=7000, sentinel_error=None)
    with pytest.raises(ValueError, match='endpoints'):
        validate(report, 'candidate', 'fingerprint')
    report['api_probes'].extend({'endpoint':path,'ok':True} for path in
        ['/api/sentinel/universe','/api/sentinel/search','/api/sentinel/assets/real-mint'])
    summary = validate(report, 'candidate', 'fingerprint')
    assert summary['sentinel_enabled'] and summary['sentinel_cycles_completed'] == 1


def test_catalog_sql_projection_preserves_public_market_output_and_private_evidence(tmp_path, monkeypatch):
    from app.sentinel import store as module
    from app.routes.sentinel import market_summary
    store = module.SentinelStore(tmp_path / 'sentinel.db')
    asset = {'mint':'A'*32,'state':'EMERGING','qualified':True,'qualification_reasons':[],
        'candles':{'4h':[{'private':'RESEARCH_PAYLOAD_ONLY'}]},'security':{},'pool_prices':[],
        'market_research':{'details':'RESEARCH_PAYLOAD_ONLY'},
        'analysis':[{'timeframe':'4h','opportunities':[], 'research':{
            'candidates':[{'thesis':{'status':'developing'}}]}}]}
    store.save({'assets':[asset]})
    original = store.snapshot()['assets'][0]
    loads = module.json.loads
    decoded = []

    def record(value):
        decoded.append(value)
        return loads(value)

    monkeypatch.setattr(module.json, 'loads', record)
    projected = store.snapshot(summary_only=True)['assets'][0]
    assert not any('RESEARCH_PAYLOAD_ONLY' in value for value in decoded)
    assert market_summary(projected) == market_summary(original)
    assert market_summary(projected)['analysis'][0]['setup_status'] == 'developing'
    assert store.snapshot()['assets'][0] == original
