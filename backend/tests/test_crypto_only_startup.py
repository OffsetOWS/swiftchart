"""The removed Forex product must not leave startup workers or public routes."""
import asyncio
import sqlite3

from fastapi.testclient import TestClient

from app import main
from app.config import get_settings
from app.utils import database


def stub_workers(monkeypatch):
    called = []
    for name in ('start_background_scanner', 'start_crypto_lifecycle_worker', 'start_sentinel_worker'):
        monkeypatch.setattr(main, name, lambda name=name: called.append(name))
    monkeypatch.setattr(main, 'install_secure_logging', lambda: None)
    # A lingering shared production flag must never re-enable the removed feature.
    monkeypatch.setattr(main.settings, 'forex_scanner_enabled', True)
    def forbidden(*_args, **_kwargs):
        raise AssertionError('Removed Forex startup was invoked')
    for name in ('start_forex_worker', 'verify_oanda_startup', 'ensure_forex_schema', 'ensure_limit_opportunity_schema'):
        monkeypatch.setattr(main, name, forbidden, raising=False)
    return called


def test_crypto_only_startup_ignores_legacy_forex_enable_flag(monkeypatch):
    called = stub_workers(monkeypatch)
    monkeypatch.setattr(main, 'init_db', lambda: called.append('database'))
    asyncio.run(main.startup())
    assert called == ['database', 'start_background_scanner', 'start_crypto_lifecycle_worker', 'start_sentinel_worker']


def test_removed_forex_public_routes_are_unavailable(monkeypatch):
    monkeypatch.setattr(main.settings, 'forex_scanner_enabled', True)
    client = TestClient(main.app)
    for method, path in [('GET', '/api/forex/pairs'), ('GET', '/api/forex/currency-strength'), ('POST', '/api/forex/scan')]:
        assert client.request(method, path).status_code == 404
    paths = {route.path for route in main.app.routes}
    assert '/api/markets' in paths and '/api/sentinel/universe' in paths


def test_startup_preserves_historical_forex_rows(monkeypatch, tmp_path):
    path = tmp_path / 'existing.db'
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE forex_signals(id INTEGER PRIMARY KEY, historical_note TEXT)')
        connection.execute("INSERT INTO forex_signals VALUES(7, 'retain historical trading data')")
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///' + str(path))
    get_settings.cache_clear()
    database._INITIALIZED = False
    stub_workers(monkeypatch)
    try:
        asyncio.run(main.startup())
        with sqlite3.connect(path) as connection:
            assert connection.execute('SELECT * FROM forex_signals').fetchall() == [(7, 'retain historical trading data')]
    finally:
        database._INITIALIZED = False
        get_settings.cache_clear()
