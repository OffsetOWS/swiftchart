"""Full active Solana catalog experiment. Writes evidence only outside the repository."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import UTC, datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from app.sentinel.config import SentinelSettings
from app.sentinel.service import SentinelService
from app.sentinel.store import SentinelStore


async def investigate(args):
    output = Path(args.output).resolve()
    repository = Path(__file__).resolve().parents[1]
    if output.is_relative_to(repository):
        raise SystemExit('Private provider evidence must be outside the repository.')
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    output.chmod(0o700)
    settings = SentinelSettings(_env_file=args.env_file, sentinel_enabled=True, sentinel_admission_enabled=False,
        sentinel_database=str(output/'sentinel.db'))
    if not settings.coingecko_api_key.get_secret_value():
        raise SystemExit('Configure COINGECKO_API_KEY in the private environment file.')
    service = SentinelService(settings, SentinelStore(settings.sentinel_database))
    await service.refresh()
    snapshot = await service.snapshot()
    if snapshot.get('error'):
        raise SystemExit(snapshot['error'])
    assets = snapshot['assets']
    stages = {}
    for name in ('established','emerging','watchlist'):
        policy = getattr(settings, f'sentinel_{name}')
        remaining = list(assets)
        counts = {'discovered_unique_base_mints':len(remaining)}
        for field, threshold in [('market_cap_usd',policy.market_cap),('liquidity_usd',policy.liquidity),('volume_24h_usd',policy.volume),('pool_age_days',policy.age_days),('transactions_24h',1)]:
            remaining = [asset for asset in remaining if asset.get(field) is not None and asset[field] >= threshold]
            counts[field] = len(remaining)
        stages[name] = counts
    report = {
        'experiment_at':datetime.now(UTC).isoformat(), 'coverage':snapshot.get('coverage'),
        'discovered_pools':snapshot.get('discovered_pools'), 'discovered_assets':len(assets),
        'provider_requests_this_cycle':snapshot.get('provider_requests'), 'cumulative_provisional_stages':stages,
        'asset_states':snapshot['counts'], 'rejection_reasons':dict(Counter(reason for asset in assets for reason in asset['qualification_reasons'])),
        'metrics_accepted_examples':[{key:asset.get(key) for key in ('symbol','mint','pool_address','candidate_tier','state','qualification_reasons')} for asset in assets if asset.get('candidate_tier') in ('ESTABLISHED','EMERGING')][:5],
        'rejected_examples':[{key:asset.get(key) for key in ('symbol','mint','pool_address','state','qualification_reasons')} for asset in assets if asset['state']=='EXCLUDED'][:5],
        'limitations':['Catalog coverage is limited to active CoinGecko Solana listings; not every onchain token.','Pool data availability and rotating candle checks are separate from catalog coverage.','Thresholds remain provisional.','A single experiment cannot establish sustained liquidity, stability, or performance.','Automatic admission remains disabled.'],
    }
    for name, value in [('snapshot.json',snapshot),('experiment.json',report)]:
        path = output/name
        path.write_text(json.dumps(value, indent=2, allow_nan=False))
        path.chmod(0o600)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',required=True)
    parser.add_argument('--output',required=True)
    asyncio.run(investigate(parser.parse_args()))
