from copy import deepcopy
import json

import pandas as pd
import pytest

from app.services.candle_provenance import freeze_provenance, prepare_candle_provenance
from app.services.score_archive import digest


def test_provenance_keeps_exact_json_evidence_and_hash_without_mutable_aliases():
    original = {"provider":"hyperliquid", "request":{"coin":"BTC"}, "candles":[{"t":1,"c":"60.900"}]}
    frozen = freeze_provenance(original)
    assert frozen == original
    assert json.dumps(frozen) == json.dumps(original)
    assert digest(frozen) == digest(original)
    assert deepcopy(frozen) is frozen
    original["candles"][0]["c"] = "changed"
    assert frozen["candles"][0]["c"] == "60.900"
    for mutate in [lambda: frozen.update({"x":1}), lambda: frozen["candles"].append({}), lambda: frozen["candles"][0].update({"c":"changed"})]:
        with pytest.raises(TypeError):
            mutate()


def test_pandas_slices_share_immutable_evidence_but_keep_independent_prices_and_attrs():
    frame = pd.DataFrame({"close":[60.0,61.0]})
    frame.attrs = {"source_snapshot":{"candles":[[1,60.0],[2,61.0]]},"market_metadata":{"symbol":"BTC"}}
    prepare_candle_provenance(frame)
    clone = frame.copy()
    assert clone.attrs["source_snapshot"] is frame.attrs["source_snapshot"]
    assert frame.iloc[0].attrs["source_snapshot"] is frame.attrs["source_snapshot"]
    clone.loc[0,"close"] = 999
    clone.attrs["market_metadata"]["symbol"] = "different"
    assert frame.iloc[0]["close"] == 60.0
    assert frame.attrs["market_metadata"]["symbol"] == "BTC"
