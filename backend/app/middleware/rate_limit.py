from __future__ import annotations

import time
import hashlib
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings


class InMemoryRateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, window_seconds: int = 60):
        super().__init__(app)
        self.window_seconds = window_seconds
        self.requests: dict[str, deque[float]] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if not request.url.path.startswith("/api"):
            return await call_next(request)

        settings = get_settings()
        limit = settings.api_rate_limit_per_minute
        if request.url.path in {"/api/analyze", "/api/top-ideas", "/api/candles"}:
            limit = settings.scanner_rate_limit_per_minute

        authorization = request.headers.get('authorization', '')
        is_data = not (request.url.path.startswith('/api/payments/') or request.url.path.startswith('/api/me/'))
        user_id = None
        if is_data and authorization.lower().startswith('bearer ') and len(authorization) <= 16400:
            cache = getattr(request.app.state, 'entitlement_cache', None)
            digest = hashlib.sha256(authorization.split(' ', 1)[1].strip().encode()).hexdigest()
            user_id = cache.rate_limit_user(digest) if cache is not None else None
        # Only a previously verified identity gets its own polling bucket. Random
        # forged tokens cannot evade the anonymous IP bucket by changing tokens.
        identity = 'user:' + user_id if user_id else 'ip:' + self._client_ip(request)
        key = f"{identity}:{request.url.path}"
        now = time.monotonic()
        bucket = self.requests[key]
        while bucket and now - bucket[0] > self.window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            return Response("Rate limit exceeded.", status_code=429, headers={"Retry-After": str(self.window_seconds)})
        bucket.append(now)
        return await call_next(request)

    @staticmethod
    def _client_ip(request: Request) -> str:
        # Uvicorn accepts forwarded headers only from loopback Nginx. Nginx
        # replaces them after verifying its own upstream proxy source.
        return request.client.host if request.client else "unknown"
