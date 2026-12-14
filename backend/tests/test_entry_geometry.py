import json
import random
import pytest

from app.strategy.geometry import validate, check_plan, historical_classification
from app.services.trade_history import save_trade_ideas, active_crypto_trade_for_symbol
from app.services.telegram_dispatch import claim_telegram_dispatches
from app.services.ai_research.gate import valid_trade_geometry
from bot.formatter import format_trade_alert
from test_canonical_telegram_dispatch import configure_db, idea


@pytest.mark.parametrize("args,reason", [
    (("LONG", 10, 11, 9, 12, 14), "VALID"),
    (("short", 10, 11, 12, 9, 8), "VALID"),
    (("LONG", 10, 10, 9, 11, 12), "VALID"),
    (("LONG", 11, 10, 9, 12, 14), "INVALID_ENTRY_RANGE"),
    (("SHORT", 11, 10, 13, 9, 8), "INVALID_ENTRY_RANGE"),
    (("LONG", 10, 11, 10, 12, 14), "INVALID_STOP_GEOMETRY"),
    (("SHORT", 10, 11, 8, 9, 7), "INVALID_STOP_GEOMETRY"),
    (("LONG", 10, 11, 10.5, 12, 14), "INVALID_RISK_DISTANCE"),
    (("LONG", 10, 11, 9, 11, 14), "INVALID_TARGET_GEOMETRY"),
    (("SHORT", 10, 11, 12, 7, 8), "INVALID_TARGET_GEOMETRY"),
    (("LONG", 10, 11, 9, 12, 12), "INVALID_TARGET_GEOMETRY"),
    (("BUY", 10, 11, 9, 12, 14), "INVALID_DIRECTION"),
    (("LONG", 10, 11, 9, 12), "MISSING_PRICE"),
])
def test_contract(args, reason):
    assert validate(*args).reason == reason


@pytest.mark.parametrize("price", [0, -1, None, float("nan"), float("inf"), -float("inf"), True])
def test_bad_numbers(price):
    assert not validate("Long", 10, 11, 9, 12, price).valid


def test_display_risk_and_rounding():
    assert validate("Long", 10, 10, 8.51, 11, 12.99, decimals=0, min_rr=2).valid
    assert validate("Long", 10, 10, 8.49, 11, 13.02, decimals=0, min_rr=2).reason == "INVALID_RISK_REWARD"
    plan = idea(entry_zone=(1.125, 1.375))
    plan.stop_loss = 1
    plan.take_profit_1, plan.take_profit_2 = 2, 3
    plan.price_decimals = 2
    assert "1.12 — 1.38" in format_trade_alert(plan)


def test_tick_and_single_target():
    assert validate("Long", 10, 10, 9, 12, family="bounce_long").valid
    assert validate("Long", 10, 10, 9, 12, 12, family="bounce_long").valid
    assert not validate("Long", 10, 10, 9, 12, 13, family="bounce_long").valid
    assert validate("Short", 10, 11, 12, 9, 8, tick="0.01").valid
    assert not validate("Short", 10, 11.01, 12, 9, 8, tick="0.05").valid
    assert not validate("Short", 10, 10.001, 12, 9, 8, decimals=2).valid
    assert not validate("Long", 10, 11, 9, 12, 14, reference=10).valid
    assert not validate("Long", 10, 11, 9, 12, 14, contract="trigger_limit").valid
    assert not validate("Long", 10, 11, 9, 12, 13, min_rr=2).valid


@pytest.mark.parametrize("levels", [
    (9769,9441,9601,9189,9080), (5380200,4833726,4965782,4615600,4516326),
    (181920,170830,174949,165997,164871),
])
def test_sorting_does_not_repair_stop_inside_zone(levels):
    a, b, *tail = levels
    assert not validate("Short", *levels).valid
    assert validate("Short", b, a, *tail).reason == "INVALID_STOP_GEOMETRY"


def test_invariants():
    rand = random.Random(702)
    for _ in range(1000):
        a,b,c,d,e = sorted(rand.sample(range(1, 100000),5))
        for side, levels in [("Long",(b,c,a,d,e)), ("Short",(c,d,e,b,a))]:
            x = validate(side,*levels)
            assert x.valid and x.original == levels and x.reference == sum(levels[:2])/2
            assert not validate(side,levels[1],levels[0],*levels[2:]).valid


def test_bad_plan_isolated_before_publication(monkeypatch,tmp_path):
    configure_db(monkeypatch,tmp_path)
    bad = idea(entry_zone=(102,100))
    good = idea(symbol="ETHUSDT")
    assert historical_classification(bad) == "INVERTED_MIDPOINT_ONLY"
    assert not valid_trade_geometry(bad.model_dump())
    with pytest.raises(ValueError):
        format_trade_alert(bad)
    assert check_plan(json.loads(good.model_dump_json())).valid
    assert len(save_trade_ideas([bad,good])) == 1
    assert active_crypto_trade_for_symbol(bad.symbol) is None
    assert [x.idea.symbol for x in claim_telegram_dispatches([123])] == ["ETHUSDT"]
