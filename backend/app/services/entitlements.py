"""Bounded, per-process entitlement cache; never grants from unverified claims."""
import asyncio
import base64
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import logging
import math
import time
from datetime import datetime
from uuid import UUID

import httpx

from fastapi import Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from app.routes.payments import bearer_token, payment_resources, verified_user

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entitlement:
    user_id: str | None
    plan: str | None
    expires_at: float | None
    token_expires_at: float
    denied: int | None = None


class EntitlementCache:
    def __init__(self, capacity=4096):
        self.capacity = capacity
        self.entries = OrderedDict()
        # Fixed-size lock stripes prevent concurrent polling from stampeding
        # Auth without retaining an unbounded lock for each supplied token.
        self.locks = [asyncio.Lock() for _ in range(64)]

    def clear(self):
        self.entries.clear()

    def invalidate_user(self, user_id):
        for key, (_, entry) in list(self.entries.items()):
            if entry.user_id == user_id:
                self.entries.pop(key, None)

    def rate_limit_user(self, digest):
        entry = self._get(digest)
        return entry.user_id if entry is not None and entry.denied != 401 else None

    def _get(self, key):
        row = self.entries.get(key)
        if row is None:
            return None
        deadline, entry = row
        now = time.time()
        if (time.monotonic() >= deadline or now >= entry.token_expires_at
                or (entry.denied is None and now >= entry.expires_at)):
            self.entries.pop(key, None)
            return None
        self.entries.move_to_end(key)
        return entry

    async def resolve(self, key, load):
        entry = self._get(key)
        if entry is not None:
            return entry
        async with self.locks[int(key[:8], 16) % len(self.locks)]:
            entry = self._get(key)
            if entry is not None:
                return entry
            started = time.monotonic()
            entry = await load()
            ttl = min(10 if entry.denied else 60, entry.token_expires_at - time.time())
            if entry.denied is None:
                ttl = min(ttl, entry.expires_at - time.time())
            # Start the 60s bound BEFORE upstream I/O, not after slow validation.
            if ttl > 0 and started + ttl > time.monotonic():
                self.entries[key] = (started + ttl, entry)
                self.entries.move_to_end(key)
                while len(self.entries) > self.capacity:
                    self.entries.popitem(last=False)
            return entry


def token_bounds(token):
    """Unverified fields may only shorten a lifetime; Auth must verify a miss."""
    try:
        parts = token.split('.')
        if len(parts) != 3:
            raise ValueError('Not a JWT')
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + '=' * (-len(parts[1]) % 4)))
        expiry = claims['exp']
        if isinstance(expiry, bool) or not isinstance(expiry, (int, float)) or not math.isfinite(expiry):
            raise ValueError('Invalid expiry')
        subject = str(UUID(claims['sub']))
        # Supabase Auth loads this session and rejects a removed session. Do not
        # accept session-less custom JWTs that cannot meet the revocation bound.
        if UUID(claims['session_id']).int == 0 or expiry <= time.time():
            raise ValueError('Expired session')
        return subject, expiry
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(401, 'Invalid or expired session.') from exc


async def entitlement_context(request: Request, authorization: str | None = Header(default=None)):
    token = bearer_token(authorization)
    subject, token_expiry = token_bounds(token)
    settings, client, store = payment_resources(request)
    cache = getattr(request.app.state, 'entitlement_cache', None)
    if cache is None:
        raise HTTPException(503, 'Entitlement service is not ready.')

    async def load():
        try:
            user_id = await verified_user(client, settings, token)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            return Entitlement(None, None, None, token_expiry, 401)
        if user_id != subject:
            return Entitlement(None, None, None, token_expiry, 401)
        rows = await store.query('profiles', {'select': 'id,plan,subscription_status,subscription_expires_at',
            'id': f'eq.{user_id}', 'limit': '1'})
        profile = rows[0] if rows else {}
        raw_expiry = profile.get('subscription_expires_at')
        expiry = datetime.fromisoformat(raw_expiry.replace('Z', '+00:00')) if raw_expiry else None
        if expiry is not None and expiry.utcoffset() is None:
            raise ValueError('Entitlement expiry must have a timezone')
        expiry = expiry.timestamp() if expiry else None
        active = (profile.get('subscription_status') == 'active' and expiry is not None
                  and expiry > time.time() and profile.get('plan') in {'basic', 'pro'})
        return Entitlement(user_id, profile.get('plan'), expiry, token_expiry, None if active else 402)

    try:
        entry = await cache.resolve(hashlib.sha256(token.encode()).hexdigest(), load)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
        logger.error('Entitlement refresh unavailable; access denied')
        raise HTTPException(503, 'Entitlement service is temporarily unavailable.')
    # Recheck absolute bounds even on a cache hit. Never serve stale grants after
    # a failed refresh, token expiry or subscription expiry.
    if time.time() >= entry.token_expires_at or entry.denied == 401:
        raise HTTPException(401, 'Your session has expired. Sign in again.')
    if entry.denied == 402 or entry.expires_at <= time.time():
        raise PlanRequired(settings.app_base_url.rstrip('/') + '/app/upgrade')
    return entry


class PlanRequired(HTTPException):
    def __init__(self, checkout_url):
        super().__init__(402, {'code': 'plan_required', 'checkout_url': checkout_url})


async def plan_required_response(request, exc):
    return JSONResponse(status_code=402, content=exc.detail)


@lru_cache
def require_plan(feature: str):
    if feature not in {'app', 'signals', 'agent'}:
        raise ValueError('Unknown paid feature')

    async def dependency(request: Request, ctx: Entitlement = Depends(entitlement_context)):
        allowed = {'pro'} if feature == 'agent' else {'basic', 'pro'}
        if ctx.plan not in allowed or ctx.denied or ctx.expires_at <= time.time():
            from app.services.payment_config import get_payment_settings
            raise PlanRequired(get_payment_settings().app_base_url.rstrip('/') + '/app/upgrade')
        request.state.paid_user_id = ctx.user_id
        return ctx

    dependency.plan_feature = feature
    return dependency
