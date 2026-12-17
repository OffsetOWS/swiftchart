import time
from fastapi.testclient import TestClient

from app.main import app
from app.sentinel.classification import classify_sentinel_asset
from app.sentinel.config import SentinelSettings
from app.sentinel.qualification import final_qualification
from app.sentinel.service import SentinelService
from app.sentinel.store import SentinelStore


def test_asset_classification_separates_emerging_and_fails_closed_on_unknown():
    valid_mint = 'G7vQWurMkgyM1111111111111111111111111111111'
    cases = [
        # Verified Solana-native / memecoin with canonical mint + CoinGecko ID
        ({'symbol': 'BIRB', 'name': 'Moonbirds', 'mint': valid_mint, 'coingecko_id': 'moonbirds'}, 'solana_emerging', True),
        ({'symbol': 'BONK', 'name': 'Bonk', 'mint': 'DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263', 'coingecko_id': 'bonk'}, 'solana_emerging', True),
        ({'symbol': 'JUP', 'name': 'Jupiter', 'mint': 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN', 'coingecko_id': 'jupiter-exchange-solana'}, 'solana_emerging', True),
        # Mint-address registry exclusions (even with generic names/symbols)
        ({'symbol': 'UNKNOWN', 'name': 'Mystery Token', 'mint': 'J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn', 'coingecko_id': 'custom-id'}, 'liquid_staking', False),
        ({'symbol': 'UNKNOWN', 'name': 'Mystery Token', 'mint': 'cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij', 'coingecko_id': 'custom-id'}, 'wrapped_bridged', False),
        ({'symbol': 'UNKNOWN', 'name': 'Mystery Token', 'mint': 'HzwqbKZw8HxMN6bF2yFZNrht3c2iXXzpKcFu7uBEDKtr', 'coingecko_id': 'custom-id'}, 'stablecoin', False),
        # Metadata exclusions
        ({'symbol': 'QQQX', 'name': 'Nasdaq xStock', 'mint': 'Xs8S1uUs1zvS1111111111111111111111111111111', 'coingecko_id': 'nasdaq-xstock'}, 'tokenized_equity', False),
        ({'symbol': 'NVDA', 'name': 'Nvidia (Backpack Securities)', 'mint': 'BpNvda1111111111111111111111111111111111111', 'coingecko_id': 'nvidia-backpack-securities'}, 'tokenized_equity', False),
        ({'symbol': 'OPENAI', 'name': 'OpenAI PreStocks', 'mint': 'PreOpenAI1111111111111111111111111111111111', 'coingecko_id': 'openai-prestocks'}, 'tokenized_equity', False),
        ({'symbol': 'PAXG', 'name': 'PAX Gold', 'mint': 'Paxg111111111111111111111111111111111111111', 'coingecko_id': 'pax-gold'}, 'stablecoin', False),
        ({'symbol': 'HYPE', 'name': 'Wormhole Bridged HYPE', 'mint': '98sMhvDwXj1RQi5c5Mndm3vPe9cBqPrbLaufMXFNMh5g', 'coingecko_id': 'wormhole-bridged-hype'}, 'wrapped_bridged', False),
        # Fail-closed on unknown/incomplete metadata: MUST NOT default to solana_emerging
        ({'symbol': 'MYSTERY', 'name': 'No CoinGecko ID', 'mint': valid_mint}, 'unclassified', False),
        ({'symbol': 'BADMINT', 'name': 'Invalid Mint', 'mint': 'not-a-valid-mint', 'coingecko_id': 'bad-mint'}, 'unclassified', False),
        ({'symbol': '', 'name': 'Missing Symbol', 'mint': valid_mint, 'coingecko_id': 'missing-sym'}, 'unclassified', False),
        ({'symbol': 'G7vQWu', 'name': valid_mint, 'mint': valid_mint, 'coingecko_id': 'placeholder'}, 'unclassified', False),
    ]
    for asset, expected_class, expected_eligible in cases:
        result = classify_sentinel_asset(asset)
        assert result['asset_class'] == expected_class, asset
        assert result['primary_feed_eligible'] is expected_eligible, asset
        if expected_eligible:
            assert result['primary_feed_exclusion_reason'] is None
        else:
            assert result['primary_feed_exclusion_reason']


def test_admission_to_publication_and_all_four_states(tmp_path, monkeypatch):
    store = SentinelStore(tmp_path / 'sentinel.db')
    now = time.time()
    ready_mint = 'G7vQWurMkgyM1111111111111111111111111111111'
    dev_mint = 'ukHH6c7mMyiW1111111111111111111111111111111'
    hist_mint = '6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN'
    qqqx_mint = 'Xs8S1uUs1zvS1111111111111111111111111111111'
    unknown_mint = 'UnkMint111111111111111111111111111111111111'

    cfg = SentinelSettings(
        _env_file=None,
        sentinel_enabled=True,
        sentinel_admission_enabled=True,
        sentinel_database=str(tmp_path / 'sentinel.db'),
    )

    # 1. Verify final_qualification promotes when sentinel_admission_enabled=True
    ready_asset = {
        'mint': ready_mint, 'symbol': 'BIRB', 'name': 'Moonbirds', 'coingecko_id': 'moonbirds',
        'pool_address': 'GUWFT7bb11111111111111111111111111111111111',
        'price_usd': 0.068, 'liquidity_usd': 1_560_000, 'volume_24h_usd': 1_600_000,
        'market_cap_usd': 20_000_000, 'pool_age_days': 120, 'transactions_24h': 500,
        'pool_prices': [{'pool_address': 'GUWFT7bb11111111111111111111111111111111111', 'price': 0.068, 'liquidity': 1_560_000}],
        'fetched_at': now, 'updated_at': '2026-12-16T15:00:00+00:00',
        'analysis': [{
            'timeframe': '4h', 'direction': 'HTF_BULLISH', 'market_regime': 'TRENDING_UP', 'reason': None,
            'opportunities': [{
                'direction': 'Long', 'strategy_decision': 'TRADE', 'entry_status': 'READY',
                'entry_zone': [0.065576, 0.069319], 'stop_loss': 0.059429,
                'take_profit_1': 0.077527, 'take_profit_2': 0.085, 'risk_reward_ratio': 2.08,
                'reason': 'Confirmed 4H breakout retest.',
            }],
        }],
    }
    previous_obs = {'fetched_at': now - 3600, 'liquidity': 1_550_000, 'volume': 1_580_000}
    final_qualification(ready_asset, 'EMERGING', cfg, previous_obs, now, [])
    assert ready_asset['qualified'] is True
    assert ready_asset['state'] == 'EMERGING'

    dev_asset = {
        'mint': dev_mint, 'symbol': 'BOME', 'name': 'BOOK OF MEME', 'coingecko_id': 'book-of-meme',
        'state': 'EMERGING', 'qualified': True, 'fetched_at': now, 'updated_at': '2026-12-16T15:00:00+00:00',
        'price_usd': 0.008, 'liquidity_usd': 7_700_000, 'volume_24h_usd': 615_000,
        'market_cap_usd': 28_000_000, 'qualification_reasons': ['All mandatory Sentinel checks passed.'],
        'analysis': [{
            'timeframe': '4h', 'direction': 'HTF_BULLISH', 'market_regime': 'TRENDING_UP',
            'reason': 'Awaiting retest confirmation.', 'opportunities': [],
            'research': {'candidates': [{
                'thesis': {'status': 'developing', 'setup_type': 'Trend Pullback', 'levels': {
                    'entry_zone': [0.0075, 0.0078], 'stop_loss': 0.0071, 'take_profit_1': 0.0086, 'take_profit_2': 0.0092, 'rr1': 2.1,
                }},
                'idea': {'reason': 'Pullback into demand zone awaiting confirmation.'},
            }]},
        }],
    }
    hist_asset = {
        'mint': hist_mint, 'symbol': 'TRUMP', 'name': 'Official Trump', 'coingecko_id': 'official-trump',
        'state': 'WATCHLIST', 'qualified': False, 'fetched_at': now, 'updated_at': '2026-12-16T15:00:00+00:00',
        'price_usd': 0.75, 'liquidity_usd': 3_200_000, 'volume_24h_usd': 2_600_000,
        'market_cap_usd': 269_000_000, 'analysis': [], 'qualification_reasons': ['Watchlist assets do not enter automatic technical scans.'],
    }
    qqqx_asset = {
        'mint': qqqx_mint, 'symbol': 'QQQX', 'name': 'Nasdaq xStock', 'coingecko_id': 'nasdaq-xstock',
        'state': 'ESTABLISHED', 'qualified': True, 'fetched_at': now, 'updated_at': '2026-12-16T15:00:00+00:00',
        'price_usd': 648.0, 'liquidity_usd': 2_300_000, 'volume_24h_usd': 1_900_000,
        'market_cap_usd': 78_000_000, 'analysis': [], 'qualification_reasons': ['All mandatory Sentinel checks passed.'],
    }
    unknown_asset = {
        'mint': unknown_mint, 'symbol': 'UNK', 'name': 'Unknown Token',
        'state': 'EMERGING', 'qualified': True, 'fetched_at': now, 'updated_at': '2026-12-16T15:00:00+00:00',
        'price_usd': 1.0, 'liquidity_usd': 1_000_000, 'volume_24h_usd': 500_000,
        'market_cap_usd': 10_000_000, 'analysis': [], 'qualification_reasons': ['All mandatory Sentinel checks passed.'],
    }

    store.save({'assets': [ready_asset, dev_asset, hist_asset, qqqx_asset, unknown_asset], 'updated_at': '2026-12-16T15:00:00+00:00', 'shadow_records': []})

    # Insert 1 recent historical (<48h on 4h -> 'historical') and 1 old (>48h on 4h -> 'expired') + 1 excluded QQQX
    t_recent = now - 6 * 3600
    t_expired = now - 72 * 3600
    with store.connect() as db:
        db.execute(
            "INSERT INTO shadow_evaluations(run_at,mint,symbol,tier,ready_count,developing_count,payload) VALUES (?,?,?,?,?,?,?)",
            (t_recent, hist_mint, 'TRUMP', 'ESTABLISHED', 1, 0,
             '{"liquidity_usd":3200000,"volume_24h_usd":2600000,"frames":[{"timeframe":"4h","market_regime":"TRENDING_UP"}],"ready_opportunities":[{"timeframe":"4h","entry_zone":[0.74,0.74],"stop_loss":0.70,"take_profit_1":0.87,"risk_reward_ratio":3.29}]}'),
        )
        db.execute(
            "INSERT INTO shadow_evaluations(run_at,mint,symbol,tier,ready_count,developing_count,payload) VALUES (?,?,?,?,?,?,?)",
            (t_expired, hist_mint, 'TRUMP', 'ESTABLISHED', 1, 0,
             '{"liquidity_usd":3200000,"volume_24h_usd":2600000,"frames":[{"timeframe":"4h","market_regime":"TRENDING_UP"}],"ready_opportunities":[{"timeframe":"4h","entry_zone":[0.71,0.71],"stop_loss":0.67,"take_profit_1":0.82,"risk_reward_ratio":2.75}]}'),
        )
        db.execute(
            "INSERT INTO shadow_evaluations(run_at,mint,symbol,tier,ready_count,developing_count,payload) VALUES (?,?,?,?,?,?,?)",
            (t_expired, qqqx_mint, 'QQQX', 'ESTABLISHED', 1, 0,
             '{"liquidity_usd":2200000,"volume_24h_usd":1900000,"frames":[{"timeframe":"4h","market_regime":"BREAKDOWN"}],"ready_opportunities":[{"timeframe":"4h","entry_zone":[648.8,648.8],"stop_loss":638.0,"take_profit_1":668.1,"risk_reward_ratio":1.78}]}'),
        )

    svc = SentinelService(settings=cfg, store=store)
    monkeypatch.setattr('app.routes.sentinel.get_sentinel_settings', lambda: cfg)
    monkeypatch.setattr('app.routes.sentinel.get_sentinel_service', lambda: svc)

    client = TestClient(app)
    res = client.get('/api/sentinel/universe')
    assert res.status_code == 200
    body = res.json()

    # Primary feed excludes QQQX (tokenized equity) AND unknown_asset (unclassified)
    mints = [a['mint'] for a in body['assets']]
    assert ready_mint in mints
    assert dev_mint in mints
    assert hist_mint in mints
    assert qqqx_mint not in mints
    assert unknown_mint not in mints
    assert body['feed_summary']['preserved_excluded_count'] == 2
    assert body['admission_enabled'] is True
    assert body['experimental_research'] is True

    # READY state verified
    birb = next(a for a in body['assets'] if a['mint'] == ready_mint)
    assert birb['analysis'][0]['setup_status'] == 'confirmed'
    assert len(birb['analysis'][0]['opportunities']) == 1

    # DEVELOPING state verified (not promoted to READY)
    bome = next(a for a in body['assets'] if a['mint'] == dev_mint)
    assert bome['analysis'][0]['setup_status'] == 'developing'
    assert bome['analysis'][0]['opportunities'] == []
    assert bome['analysis'][0]['developing_setup']['entry_zone'] == [0.0075, 0.0078]

    # Historical vs Expired states verified without misclassification
    hist = body['historical_ready']
    assert len(hist) == 2
    assert hist[0]['status'] == 'historical'
    assert hist[1]['status'] == 'expired'
    assert all(h['mint'] == hist_mint for h in hist)

    # Preserved unknown asset still readable via direct asset detail with unclassified tag
    unk_detail = client.get(f'/api/sentinel/assets/{unknown_mint}')
    assert unk_detail.status_code == 200
    assert unk_detail.json()['asset_class'] == 'unclassified'
    assert unk_detail.json()['primary_feed_eligible'] is False
