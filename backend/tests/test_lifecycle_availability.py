import asyncio
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from app.exchanges.base import HistoricalDataUnavailable, MarketDataUnavailable
from app.exchanges.hyperliquid import HyperliquidClient
from app.services import trade_history
from test_canonical_telegram_dispatch import configure_db, idea, row, save
from test_tracking_corrections import bars


@pytest.mark.parametrize("response,reason", [
    (HistoricalDataUnavailable("MARKET_ABSENT_FROM_CAPTURE"), "MARKET_ABSENT_FROM_CAPTURE"),
    (pd.DataFrame(), "EMPTY_CANDLE_HISTORY"),
    (pd.DataFrame(columns=["timestamp","open","high","low","close","volume"]), "EMPTY_CANDLE_HISTORY"),
])
def test_gap_keeps_original_record_and_next_market_runs(monkeypatch,tmp_path,caplog,response,reason):
    configure_db(monkeypatch,tmp_path)
    first=save(idea(symbol="GAPUSDT"))
    other=save(idea(symbol="NEXTUSDT"))
    before=row(first)
    valid=pd.DataFrame(bars((100,102,99,101)))
    fetch=AsyncMock(side_effect=[response,valid])
    monkeypatch.setattr(trade_history,"get_candles_cached",fetch)
    writes=[]
    monkeypatch.setattr(trade_history,"update_outcome",lambda key,outcome:writes.append(key))
    result=asyncio.run(trade_history._evaluate_rows([before,row(other)]))
    assert row(first)==before and writes==[other]
    assert result["checked"]==1 and result["errors"]==0
    assert result["data_unavailable"]==1 and result["data_unavailable_reasons"]=={reason:1}
    assert "DATA_UNAVAILABLE reason="+reason in caplog.text


@pytest.mark.parametrize("error", [KeyError("unexpected"), TimeoutError(), MarketDataUnavailable("provider down"),
                                   ValueError("bad payload"), pd.DataFrame(columns=["unexpected"])])
def test_unexpected_errors_stay_errors(monkeypatch,tmp_path,error):
    configure_db(monkeypatch,tmp_path)
    before=row(save(idea()))
    monkeypatch.setattr(trade_history,"get_candles_cached",AsyncMock(side_effect=[error]))
    result=asyncio.run(trade_history._evaluate_rows([before]))
    assert result["errors"]==1 and result["checked"]==result["data_unavailable"]==0
    assert row(before["id"])==before


@pytest.mark.parametrize("response",[None,{},[{}],[dict(t=1,o="bad",c=1,h=2,l=1,v=1)]])
def test_malformed_provider_payload_is_not_absent_history(monkeypatch,response):
    client=HyperliquidClient()
    monkeypatch.setattr(client,"_post_info",AsyncMock(return_value=response))
    with pytest.raises((KeyError,ValueError)):
        asyncio.run(client.get_candles("TESTUSDT","4h"))
