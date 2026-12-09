import asyncio
import re

from fastapi import APIRouter, Header, HTTPException, Query

from app.services.authentication import require_user_id
from app.sentinel.config import get_sentinel_settings
from app.sentinel.service import get_sentinel_service
from app.sentinel.explanation import qualification_explanation
from app.sentinel.research import asset_intelligence

router = APIRouter(prefix='/sentinel')


def enabled_service():
    if not get_sentinel_settings().sentinel_enabled:
        raise HTTPException(503, 'Sentinel is not enabled yet.')
    return get_sentinel_service()


@router.get('/universe')
async def universe():
    snapshot = await enabled_service().snapshot(summary_only=True)
    snapshot.pop('shadow_summary', None)
    snapshot.pop('shadow_records', None)
    # Charts are loaded on asset selection, not in every recurring universe poll.
    snapshot['assets'] = [market_summary(asset)
        for asset in snapshot['assets'] if asset['state'] != 'EXCLUDED']
    return snapshot


@router.get('/search')
async def search(q: str = Query(min_length=2, max_length=100)):
    result = await enabled_service().search(q)
    result['assets'] = [market_summary(asset, include_reasons=False) for asset in result['assets']]
    return result


@router.post('/scan', status_code=202)
async def scan(authorization: str | None = Header(default=None)):
    service = enabled_service()
    await require_user_id(authorization)
    service.trigger()
    return {'status':'scheduled', 'message':'Discovery uses the shared scan schedule and request budget.'}


@router.get('/assets/{mint}')
async def asset_detail(mint: str):
    if not re.fullmatch(r'[1-9A-HJ-NP-Za-km-z]{32,44}', mint):
        raise HTTPException(422, 'Invalid Solana mint address.')
    service = enabled_service()
    asset = await service.asset(mint)
    if not asset:
        raise HTTPException(404, 'Asset is not available in Sentinel.')
    intelligence = asset_intelligence(asset)
    # Attach already-cached AI research reports read-only (never triggers or blocks on LLM).
    try:
        from app.services.ai_research import get_ai_research_service
        ai_service = get_ai_research_service()
        for frame in intelligence.get('frames') or []:
            for candidate in frame.get('candidates') or []:
                if (candidate.get('thesis') or {}).get('status') == 'confirmed' and candidate.get('idea'):
                    cached = await asyncio.to_thread(ai_service.get_cached, candidate['idea'], source='sentinel', sentinel_asset=asset)
                    if cached is not None:
                        candidate['ai_research'] = cached.model_dump(mode='json')
    except Exception:
        pass
    return asset | {'qualification_history':await asyncio.to_thread(service.store.history, mint), 'intelligence':intelligence,
        'qualification_explanation':qualification_explanation(asset, service.settings)}


def market_summary(asset, include_reasons=True):
    value = {key:item for key,item in asset.items() if key not in ('candles','security','pool_prices','market_research','qualification_reasons','qualification_explanation','intelligence','shadow_analysis','shadow_qualified','shadow_tier','candle_issues')}
    value['analysis'] = [{key:item for key,item in analysis.items() if key != 'research'} for analysis in asset.get('analysis',[])]
    for row, original in zip(value['analysis'],asset.get('analysis',[])):
        candidates = (original.get('research') or {}).get('candidates',[])
        eligible = asset.get('qualified') is True and not asset.get('stale') and asset.get('state') in ('ESTABLISHED','EMERGING')
        ready = any(str(op.get('direction')).lower()=='long' and op.get('strategy_decision')=='TRADE' and op.get('entry_status')=='READY' for op in row.get('opportunities',[]))
        row['setup_status'] = 'not_evaluated' if not eligible else 'confirmed' if ready else 'developing' if any(c.get('thesis',{}).get('status')=='developing' for c in candidates) else 'no_trade'
    if include_reasons:
        value['qualification_reasons'] = asset.get('qualification_reasons',[])
    return value
