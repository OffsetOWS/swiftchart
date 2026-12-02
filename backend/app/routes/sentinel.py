import asyncio
import os
import re

from fastapi import APIRouter, Header, HTTPException
import httpx

from app.sentinel.config import get_sentinel_settings
from app.sentinel.service import get_sentinel_service

router = APIRouter(prefix='/sentinel')


def enabled_service():
    if not get_sentinel_settings().sentinel_enabled:
        raise HTTPException(503, 'Sentinel is not enabled yet.')
    return get_sentinel_service()


@router.get('/universe')
async def universe():
    snapshot = await enabled_service().snapshot()
    # Charts are loaded on asset selection, not in every recurring universe poll.
    snapshot['assets'] = [{key:value for key,value in asset.items() if key != 'candles'} for asset in snapshot['assets']]
    return snapshot


@router.post('/scan', status_code=202)
async def scan(authorization: str | None = Header(default=None)):
    service = enabled_service()
    if not authorization or not authorization.lower().startswith('bearer '):
        raise HTTPException(401, 'Sign in to scan Solana markets.')
    url = os.getenv('SUPABASE_URL') or os.getenv('VITE_SUPABASE_URL')
    anon_key = os.getenv('SUPABASE_ANON_KEY') or os.getenv('VITE_SUPABASE_ANON_KEY')
    if not url or not anon_key:
        raise HTTPException(503, 'Authentication service is unavailable.')
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(f'{url.rstrip("/")}/auth/v1/user', headers={'Authorization':authorization, 'apikey':anon_key})
        if response.status_code >= 500 or response.status_code == 429:
            raise HTTPException(503, 'Authentication service is unavailable.')
        if response.status_code != 200 or not response.json().get('id'):
            raise HTTPException(401, 'Your session has expired. Please sign in again.')
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, 'Authentication service is unavailable.') from None
    service.trigger()
    return {'status':'scheduled', 'message':'Discovery uses the shared scan schedule and request budget.'}


@router.get('/assets/{mint}')
async def asset_detail(mint: str):
    if not re.fullmatch(r'[1-9A-HJ-NP-Za-km-z]{32,44}', mint):
        raise HTTPException(422, 'Invalid Solana mint address.')
    service = enabled_service()
    snapshot = await service.snapshot()
    asset = next((asset for asset in snapshot['assets'] if asset['mint'] == mint), None)
    if not asset:
        raise HTTPException(404, 'Asset has not been discovered by Sentinel.')
    return asset | {'qualification_history':await asyncio.to_thread(service.store.history, mint)}
