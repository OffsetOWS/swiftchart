"""Loopback-only Auth/profile fixture for the offline release harness.

The real payment_context and require_plan execute over HTTP. No production
credentials, dependency overrides or entitlement bypass are used. This module
is not part of the backend deployment payload.
"""
from datetime import UTC, datetime, timedelta
import base64
import json
import secrets

from fastapi import Request
from fastapi.responses import JSONResponse

USERS = {kind: f'00000000-0000-4000-8000-{index:012d}'
         for index, kind in enumerate(('active', 'free', 'expired'), 1)}


def fixture_token(seed, kind, expires_at):
    """Ephemeral JWT-shaped fixture tokens, accepted only by the loopback Auth."""
    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b'=').decode()
    payload = {'sub': USERS[kind], 'session_id': USERS[kind], 'exp': expires_at}
    return '.'.join((encode(b'{"alg":"HS256","typ":"JWT"}'),
                     encode(json.dumps(payload).encode()), encode(f'{seed}-{kind}'.encode())))


def guard_request(client, url):
    # PaymentStore uses relative paths. Resolve exactly as httpx does before
    # checking the destination; missing/remote hosts still fail closed.
    if client.base_url.join(url).host not in {'127.0.0.1', 'localhost', '::1'}:
        raise RuntimeError('Offline soak prohibits external connections')


def install(app, token: str, service_key: str, expires_at: int):
    tokens = {kind: fixture_token(token, kind, expires_at) for kind in USERS}
    def service_request(request):
        return secrets.compare_digest(request.headers.get('apikey', ''), service_key)

    @app.get('/offline-supabase/auth/v1/user', include_in_schema=False)
    async def auth_user(request: Request):
        if not service_request(request):
            return JSONResponse({'message': 'Denied'}, status_code=401)
        bearer = request.headers.get('authorization', '')
        for kind, user_id in USERS.items():
            if secrets.compare_digest(bearer, f'Bearer {tokens[kind]}'):
                return {'id': user_id}
        return JSONResponse({'message': 'Denied'}, status_code=401)

    @app.post('/offline-supabase/rest/v1/rpc/consume_payment_rate_limit', include_in_schema=False)
    async def rate_limit(request: Request):
        if not service_request(request):
            return JSONResponse({'message': 'Denied'}, status_code=401)
        return True

    @app.get('/offline-supabase/rest/v1/profiles', include_in_schema=False)
    async def profile(request: Request):
        if not service_request(request):
            return JSONResponse({'message': 'Denied'}, status_code=401)
        for kind, user_id in USERS.items():
            if request.query_params.get('id') != f'eq.{user_id}':
                continue
            return [{'id': user_id, 'plan': 'basic' if kind != 'free' else None,
                # Expired intentionally retains active status to catch status-only gates.
                'subscription_status': 'free' if kind == 'free' else 'active',
                'subscription_expires_at': (datetime.now(UTC) + timedelta(days=1 if kind == 'active' else -1)).isoformat()}]
        return []
