"""Offline evidence-integrity scenarios. Fixtures never represent live market opportunities."""
from copy import deepcopy
from types import SimpleNamespace
import pandas as pd
import pytest

from app.sentinel.research import analysis_record, asset_intelligence, levels, thesis
from app.sentinel.catalog import market_research
from app.sentinel.explanation import qualification_explanation
from app.sentinel.config import SentinelSettings
from app.strategy.decision_engine import evaluate_strategy_decision
from app.models.schemas import TradeIdea, AnalysisResponse, Zone


def candidate(**updates):
    value = dict(symbol='TEST_MINT',timeframe='4h',exchange='coingecko',direction='Long',
        market_regime='RANGE_BOUND',higher_timeframe_bias='HTF_BULLISH',setup_family='range_mean_reversion',
        entry_zone=(99,101),stop_loss=95,take_profit_1=110,take_profit_2=120,risk_reward_ratio=4,
        reason='Price tested support at 101, and buyers defended support at 101. Stop anchor swing level: 96.',
        confidence_score=80,invalid_condition='Invalid if a 4H candle closes below 95.',
        reversal_confirmations=['confirmed bullish sweep'],trend_alignment='range-trade')
    return TradeIdea(**(value | updates))


def recorded(idea=None, no_trade=None):
    asset = {'mint':'A'*32,'symbol':'ACTUAL-IDENTITY','updated_at':'2026-12-01T00:00:00Z','qualified':True,'state':'EMERGING','stale':False}
    bars=pd.DataFrame([dict(timestamp='2026-11-30T20:00:00Z',open=99,high=103,low=98,close=100,volume=50)])
    ideas=[] if idea is None else [idea]
    for entry in ideas:
        evaluate_strategy_decision(entry)
    result=AnalysisResponse(symbol=asset['mint'],timeframe='4h',exchange='coingecko',current_price=100,
        market_condition='RANGE_BOUND',support_zones=[Zone(type='support',lower=96,upper=100,strength=80,touches=3)],
        resistance_zones=[Zone(type='resistance',lower=120,upper=122,strength=80,touches=3)],
        liquidity_sweeps=[],trade_ideas=ideas,higher_timeframe_bias='HTF_BULLISH',no_trade_reason=no_trade)
    research=analysis_record(result,asset,'4h',bars)
    asset['analysis']=[{'timeframe':'4h','research':research,'opportunities':[entry.model_dump(mode='json') for entry in ideas if entry.strategy_decision=='TRADE' and entry.entry_status=='READY' and entry.direction=='Long']}]
    return asset,research


def test_real_decision_gate_drives_all_ten_thesis_sections_without_changing_prices():
    idea=candidate(); before=deepcopy(idea.model_dump(mode='json'))
    asset,research=recorded(idea)
    result=asset_intelligence(asset)['frames'][1]
    assert result['status']=='confirmed'
    note=result['candidates'][0]['thesis']
    assert len(note['sections'])==10
    assert note['levels']['entry_zone']==list(before['entry_zone'])
    assert note['levels']['stop_loss']==before['stop_loss']
    assert note['levels']['rr1']==2 and note['levels']['rr2']==4
    text=str(note)
    assert 'ACTUAL-IDENTITY' in text and 'confirmed bullish sweep' in text
    assert 'range boundaries' in text and 'recorded swing at $96' in text
    assert 'profit guarantee' not in text
    assert research['analysis_version']==asset_intelligence(asset)['frames'][1]['analysis_version']


@pytest.mark.parametrize('update,status',[
    ({'entry_status':'WAIT_FOR_RETEST'},'developing'),
    ({'market_regime':'BREAKOUT','setup_family':'breakout'},'no_trade'),
    ({'direction':'Short','entry_zone':(99,101),'stop_loss':105,'take_profit_1':90,'take_profit_2':80},'no_trade'),
])
def test_developing_disabled_and_bearish_decisions_never_become_spot_entries(update,status):
    asset,research=recorded(candidate(**update))
    assert asset_intelligence(asset)['frames'][1]['status']==status
    assert not asset['analysis'][0]['opportunities']
    if update.get('direction')=='Short':
        assert not research['candidates']


@pytest.mark.parametrize('update',[{'stale':True},{'qualified':False,'state':'WATCHLIST'},{'qualified':False,'state':'EXCLUDED'}])
def test_qualification_and_freshness_override_stored_confirmed_thesis(update):
    asset,_=recorded(candidate());asset.update(update)
    for frame in asset_intelligence(asset)['frames']:
        assert frame['status']=='not_evaluated' and frame['candidates']==[]
        assert 'bearish' in frame['summary'] or 'Fresh' in frame['summary']


def test_no_trade_keeps_actual_blocking_reason_and_missing_evidence_stays_unavailable():
    asset,_=recorded(no_trade='NO TRADE: not enough clean support/resistance structure.')
    assert 'not enough clean support/resistance' in asset_intelligence(asset)['frames'][1]['summary']
    asset['analysis'][0].pop('research')
    assert asset_intelligence(asset)['frames'][1]['status']=='unavailable'


def test_unknown_target_basis_and_invalid_level_geometry_are_not_invented():
    idea=candidate().model_dump(mode='json');idea.update(strategy_decision='TRADE',entry_status='READY',take_profit_1=111)
    note=thesis(idea,{'symbol':'TEST','timeframe':'4h','current_price':105})
    assert 'calculation basis was not retained' in str(note)
    assert 'chasing price' in str(note)
    assert levels(idea | {'stop_loss':102}) is None
    assert levels(idea | {'entry_zone':[True,101]}) is None


def test_conflicting_bias_and_detected_exhaustion_remain_visible():
    asset,_=recorded(candidate(higher_timeframe_bias='HTF_BEARISH',trend_alignment='counter-trend',exhaustion_risk='High'))
    note=asset_intelligence(asset)['frames'][1]['candidates'][0]['thesis']
    risk=next(s for s in note['sections'] if s['title']=='Conflicting evidence and risks')['items']
    assert any('bearish' in value for value in risk)
    assert any('exhaustion risk is high' in value for value in risk)


def test_provider_market_scopes_preserve_negative_changes_and_optional_absence():
    mint,address='A'*32,'B'*32
    pool={'attributes':{'address':address,'reserve_in_usd':'2000','volume_usd':{'h24':'3000'},
        'price_change_percentage':{'h24':'-12'},'transactions':{'h24':{'buys':3,'sells':2,'buyers':2,'sellers':1}}},
        'relationships':{'base_token':{'data':{'id':'solana_'+mint}},'dex':{'data':{'id':'raydium'}}}}
    research=market_research({'volume_usd':{'h24':'9000'}},[pool],mint,address,0)
    primary=research['pools'][0]
    assert primary['price_change_percentage']['h24']==-12
    assert primary['transactions']['h24']['buyers']==2
    assert primary['transactions']['h24']['unique_traders'] is None
    assert research['token_volume_usd']['h24']==9000 and primary['volume_usd']['h24']==3000
    pool['relationships']={'quote_token':{'data':{'id':'solana_'+mint}}}
    assert market_research({},[pool],mint,address,0)['pools'][0]['price_change_percentage']['h24'] is None
    assert market_research({},[pool],'C'*32,address,0)['pools']==[]
    pool['attributes'].update(volume_usd=None,transactions={'h24':None},price_change_percentage=None)
    missing=market_research({'volume_usd':None},[pool],mint,address,0)
    assert missing['token_volume_usd']['h24'] is None and missing['pools'][0]['transactions']['h24']['buys'] is None


def test_qualification_groups_thresholds_and_missing_security_are_honest():
    settings=SentinelSettings(_env_file=None)
    asset={'qualified':False,'state':'WATCHLIST','symbol':'TEST','volume_24h_usd':2e6,'liquidity_usd':5e5,
        'market_cap_usd':8e6,'pool_age_days':100,'transactions_24h':50,'price_usd':1,'candles':{},'qualification_reasons':[]}
    explanation=qualification_explanation(asset,settings)
    volume=next(c for c in explanation['checks'] if 'volume' in c['title'])
    assert volume['required']==1e6 and volume['observed']==2e6
    assert 'Chart history' in explanation['pending_requirements']
    assert not any(c['group']=='Token Security' for c in explanation['checks'])


def test_old_snapshot_enrichment_requires_exact_identity_and_metrics(tmp_path):
    from app.sentinel.store import SentinelStore
    from app.sentinel.catalog import catalog_market_assets
    mint,address='A'*32,'B'*32
    token={'id':'solana_'+mint,'attributes':{'address':mint,'market_cap_usd':'8000000','fdv_usd':'9000000'},
        'relationships':{'top_pools':{'data':[{'id':'solana_'+address}]}}}
    pool={'id':'solana_'+address,'attributes':{'address':address,'base_token_price_usd':'1','reserve_in_usd':'500000','volume_usd':{'h24':'2000000'},
        'transactions':{'h24':{'buys':40,'sells':60,'buyers':20}},'pool_created_at':'2025-01-01T00:00:00+00:00'},
        'relationships':{'base_token':{'data':{'id':'solana_'+mint}},'dex':{'data':{'id':'fixture-dex'}}}}
    asset=catalog_market_assets([{'mint':mint,'symbol':'TEST'}],[token],{pool['id']:pool},1760000000)[0]
    asset.pop('market_research')
    store=SentinelStore(tmp_path/'sentinel.db')
    store.cache('/onchain/networks/solana/tokens/multi/'+mint+'{"include":"top_pools"}',{'data':[token],'included':[pool]},-1)
    metadata=store.research_metadata(asset)
    assert metadata['pools'][0]['transactions']['h24']['buyers']==20
    assert metadata['updated_at']==asset['updated_at']
    assert store.research_metadata(asset | {'volume_24h_usd':123}) is None


def test_superseded_or_mismatched_confirmed_evidence_is_suppressed():
    asset,_=recorded(candidate())
    asset['updated_at']='2026-12-02'
    assert asset_intelligence(asset)['frames'][1]['status']=='unavailable'
    asset,_=recorded(candidate())
    asset['analysis'][0]['opportunities'][0]['stop_loss']=94
    assert not asset_intelligence(asset)['frames'][1]['candidates']


@pytest.mark.parametrize('developing',[False,True])
def test_thesis_consumes_genuine_bounce_detector_outputs(monkeypatch,developing):
    from test_bounce_long import _detect,_hype_fixture
    frame=_hype_fixture()
    if developing:
        frame=frame.iloc[:180].copy();frame.loc[177,'close']=60.6
    idea=_detect(monkeypatch,frame)
    assert idea is not None
    data=idea.model_dump(mode='json')
    note=thesis(data,{'symbol':idea.symbol,'timeframe':idea.timeframe,'current_price':float(frame.close.iloc[-1]),'market_regime':idea.market_regime,'higher_timeframe_bias':idea.higher_timeframe_bias,'_dataframe':frame})
    assert note['status']==('developing' if developing else 'confirmed')
    assert note['levels']['entry_zone']==list(idea.entry_zone)
    assert note['levels']['stop_loss']==idea.stop_loss
    assert note['levels']['take_profit_1']==idea.take_profit_1
    text=str(note)
    assert 'higher low pivot' in text and 'same objective for TP1 and TP2' in text
    assert 'higher-timeframe bias is bearish' in text.lower()


def test_history_labels_derive_from_recorded_transitions_without_new_qualification_rules(tmp_path):
    from app.sentinel.store import SentinelStore
    store=SentinelStore(tmp_path/'sentinel.db')
    for state in ('WATCHLIST','EMERGING','WATCHLIST','ESTABLISHED','EXCLUDED'):
        store.save({'assets':[{'mint':'A'*32,'state':state,'qualified':state in ('EMERGING','ESTABLISHED'),'qualification_reasons':[state]}]})
    assert [row['event'] for row in store.history('A'*32)]==['suspended','promoted','returned_to_watchlist','promoted','discovered']
