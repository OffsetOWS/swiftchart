"""Read-only replay of captured CoinGecko responses for the offline release gate.

Only recorded responses are returned. Timestamps and prices stay unchanged;
missing requests remain unavailable. This is never a live-data approval.
"""
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import unquote

import httpx


class CapturedCoinGecko:
    def __init__(self, database):
        path = Path(database).resolve()
        self.responses = {}
        self.requests = self.misses = 0
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as connection:
            for key, payload in connection.execute('SELECT key,payload FROM cache'):
                if not key.startswith('/') or '{' not in key:
                    continue
                offset = key.index('{')
                params = json.loads(key[offset:])
                identity = self.identity(key[:offset], params)
                self.responses[identity] = json.loads(payload)
        if not any(path == '/coins/list' for path, _ in self.responses):
            raise ValueError('Captured CoinGecko catalog is required')
        self.digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.transport = httpx.MockTransport(self.respond)

    @staticmethod
    def identity(path, params):
        return unquote(path), tuple(sorted((key, str(value)) for key, value in params.items()))

    def respond(self, request):
        self.requests += 1
        path = request.url.path.removeprefix('/api/v3')
        payload = self.responses.get(self.identity(path, dict(request.url.params)))
        if payload is None:
            self.misses += 1
            return httpx.Response(503, json={'error':'Response unavailable in offline capture'})
        return httpx.Response(200, json=payload)
