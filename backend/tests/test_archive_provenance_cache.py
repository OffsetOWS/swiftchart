import json

import pandas as pd
import pytest

from app.services import score_archive as archive
from app.services.candle_provenance import freeze_provenance


def frame(source):
    data = pd.DataFrame([{'timestamp': pd.Timestamp('2026-12-01T00:00:00Z'), 'open': 1., 'high': 2., 'low': .5, 'close': 1.5, 'volume': 10., 'complete': True}])
    data.attrs.update(source_snapshot=source, requested_at='2026-12-01T04:00:00Z', fetched_at='2026-12-01T04:00:01Z')
    return data


def snapshot(data):
    return archive.candle_snapshot(data, exchange='hyperliquid', symbol='BTCUSDT', timeframe='4h')


def test_cached_provider_evidence_has_identical_archive_bytes(monkeypatch):
    source = freeze_provenance({'raw': [{'close': 1.5, 'missing': float('nan')}], 'provider': 'captured'})
    data = frame(source)
    cached = snapshot(data)
    helper = archive._normalized_candle_source
    with monkeypatch.context() as patch:
        patch.setattr(archive, '_normalized_candle_source', lambda value: value)
        legacy = snapshot(data)
    assert archive.encode(cached) == archive.encode(legacy)
    assert archive._snapshot_blob(cached) == archive._snapshot_blob(legacy)
    assert snapshot(data)['source'] is cached['source']
    assert helper(source) is cached['source']
    with pytest.raises(TypeError):
        cached['source']['raw'][0]['close'] = 999


def test_mutable_provider_evidence_is_recaptured_after_changes():
    source = {'raw': [{'close': 1.5}]}
    data = frame(source)
    first = snapshot(data)
    source['raw'][0]['close'] = 9.
    second = snapshot(data)
    assert archive.digest(first) != archive.digest(second)
    assert first['source']['raw'][0]['close'] == 1.5
    assert second['source']['raw'][0]['close'] == 9.


def test_provider_cache_is_bounded_and_preserves_each_sources_content():
    for i in range(archive._SOURCE_CACHE_LIMIT + 10):
        source = freeze_provenance({'raw': [{'close': i}]})
        assert archive._normalized_candle_source(source)['raw'][0]['close'] == i
    assert len(archive._SOURCE_CACHE) <= archive._SOURCE_CACHE_LIMIT
