"""One connection pool per API process; credentials belong to each request."""
from contextlib import asynccontextmanager

import httpx
from fastapi import HTTPException

from app.services.supabase_headers import service_headers


@asynccontextmanager
async def payment_lifespan(app):
    from app.services.entitlements import EntitlementCache

    app.state.entitlement_cache = EntitlementCache()
    async with httpx.AsyncClient(
        timeout=10, trust_env=False,
        limits=httpx.Limits(max_connections=128, max_keepalive_connections=32,
                           keepalive_expiry=30),
    ) as client:
        app.state.payment_http = client
        try:
            yield
        finally:
            app.state.entitlement_cache.clear()
            app.state.payment_http = None


def payment_client(request):
    client = getattr(request.app.state, 'payment_http', None)
    if client is None or client.is_closed:
        raise HTTPException(503, 'Payment service is not ready.')
    return client


class SupabaseHTTP:
    """Scope REST URLs/headers without putting service keys on the shared pool."""
    def __init__(self, client, settings):
        self.client = client
        self.base_url = settings.supabase_url.rstrip('/') + '/rest/v1/'
        self.headers = service_headers(settings.supabase_service_role_key.get_secret_value())
        self.timeout = settings.payments_request_timeout_seconds

    async def get(self, path, **kwargs):
        return await self.client.get(self.base_url + path, headers=self.headers,
                                     timeout=self.timeout, **kwargs)

    async def post(self, path, **kwargs):
        return await self.client.post(self.base_url + path, headers=self.headers,
                                      timeout=self.timeout, **kwargs)
