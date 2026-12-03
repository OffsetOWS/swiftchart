"""CoinGecko Pro transport. Errors deliberately exclude headers, URLs and bodies."""
import asyncio
from email.utils import parsedate_to_datetime
import json
import time
from urllib.parse import quote

import httpx
from app.sentinel.qualification import ADDRESS
from app.sentinel.stablecoins import CACHE_KEY, CATEGORIES, classified_usd_ids


class ProviderUnavailable(Exception):
    pass


class CoinGeckoClient:
    def __init__(self, settings, store, transport=None):
        self.settings, self.store = settings, store
        self.requests = 0
        self.lock = asyncio.Lock()
        self.last_request = 0.0
        self.client = httpx.AsyncClient(base_url="https://pro-api.coingecko.com/api/v3", timeout=12, follow_redirects=False, transport=transport,
            headers={"x-cg-pro-api-key": settings.coingecko_api_key.get_secret_value()})

    async def close(self):
        await self.client.aclose()

    async def get(self, path, params=None, ttl=300, *, array=False):
        if not self.settings.coingecko_api_key.get_secret_value():
            raise ProviderUnavailable("CoinGecko is not configured.")
        cache_key = path + json.dumps(params or {}, sort_keys=True)
        cached = await asyncio.to_thread(self.store.cached, cache_key)
        if cached is not None:
            return cached
        async with self.lock:
            cached = await asyncio.to_thread(self.store.cached, cache_key)
            if cached is not None:
                return cached
            for attempt in range(3):
                if self.requests >= self.settings.sentinel_cycle_request_budget:
                    raise ProviderUnavailable("Sentinel cycle request budget reached.")
                permitted = await asyncio.to_thread(self.store.claim_request, self.settings.sentinel_daily_request_budget, self.settings.sentinel_monthly_request_budget)
                if not permitted:
                    raise ProviderUnavailable("Sentinel provider request budget reached.")
                self.requests += 1
                delay = self.settings.sentinel_request_spacing_seconds - (time.monotonic()-self.last_request)
                if delay > 0:
                    await asyncio.sleep(delay)
                self.last_request = time.monotonic()
                try:
                    response = await self.client.get(path, params=params)
                except httpx.HTTPError:
                    if attempt < 2:
                        await asyncio.sleep(2**attempt)
                        continue
                    raise ProviderUnavailable("CoinGecko could not be reached.") from None
                if response.status_code == 429 or response.status_code >= 500:
                    retry = response.headers.get("Retry-After", "")
                    try:
                        seconds = float(retry)
                    except ValueError:
                        try:
                            seconds = parsedate_to_datetime(retry).timestamp()-time.time()
                        except (TypeError, ValueError, OverflowError):
                            seconds = 2**attempt
                    if seconds > 30 or attempt == 2:
                        raise ProviderUnavailable("CoinGecko is temporarily rate limited or unavailable.")
                    await asyncio.sleep(max(0, seconds))
                    continue
                if response.status_code != 200:
                    raise ProviderUnavailable(f"CoinGecko request failed ({response.status_code}).")
                try:
                    payload = response.json()
                    valid = isinstance(payload, list) if array else isinstance(payload, dict) and 'data' in payload
                    if not valid:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise ProviderUnavailable("CoinGecko returned an invalid response.") from None
                await asyncio.to_thread(self.store.cache, cache_key, payload, ttl)
                return payload

    async def catalog(self):
        rows = await self.get('/coins/list', {'include_platform':'true', 'status':'active'},
            ttl=self.settings.sentinel_catalog_ttl_seconds, array=True)
        catalog = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('platforms', {}), dict):
                raise ProviderUnavailable('CoinGecko catalog response is invalid.')
            mint = row.get('platforms', {}).get('solana')
            # Native SOL has no SPL contract in the coin catalog. Its spot pools
            # use the canonical wrapped SOL mint, never a ticker-derived address.
            if row.get('id') == 'solana' and not mint:
                mint = 'So11111111111111111111111111111111111111112'
            if not mint:
                continue
            if not isinstance(mint, str) or not ADDRESS.fullmatch(mint) or not row.get('id'):
                raise ProviderUnavailable('CoinGecko Solana catalog identity is invalid.')
            entry = catalog.setdefault(mint, {'mint':mint, 'coingecko_id':row['id'], 'coingecko_ids':[],
                'name':row.get('name') or row['id'], 'symbol':str(row.get('symbol') or mint[:6]).upper()})
            entry['coingecko_ids'].append(row['id'])
        if not catalog:
            raise ProviderUnavailable('CoinGecko Solana catalog is unavailable.')
        return sorted(catalog.values(), key=lambda entry:entry['mint'])

    async def usd_stablecoin_ids(self):
        ids = set()
        for category in CATEGORIES:
            page = 1
            while True:
                rows = await self.get('/coins/markets', {'vs_currency':'usd','category':category,
                    'per_page':250,'page':page,'order':'id_asc'}, ttl=86400, array=True)
                if (not rows and page == 1) or any(not isinstance(row,dict) or not isinstance(row.get('id'),str) or not row['id'] for row in rows):
                    raise ProviderUnavailable('Stablecoin classification is unavailable.')
                ids.update(classified_usd_ids(rows,category))
                if len(rows)<250:
                    break
                page += 1
        # Identity classifications persist separately from price freshness. A
        # provider outage must not reintroduce already excluded stablecoins.
        await asyncio.to_thread(self.store.cache, CACHE_KEY, sorted(ids), 86400)
        return ids

    async def token_markets(self, entries):
        if not 1 <= len(entries) <= 50:
            raise ValueError('Token market batches require 1–50 catalog entries.')
        requested = {entry['mint'] for entry in entries}
        addresses = ','.join(entry['mint'] for entry in entries)
        result = await self.get(f'/onchain/networks/solana/tokens/multi/{addresses}', {'include':'top_pools'})
        rows, included = result.get('data'), result.get('included', [])
        if not isinstance(rows, list) or not isinstance(included, list):
            raise ProviderUnavailable('CoinGecko token market response is invalid.')
        seen = set()
        for row in rows:
            mint = row.get('attributes', {}).get('address') if isinstance(row, dict) else None
            if mint not in requested or row.get('id') != f'solana_{mint}' or mint in seen:
                raise ProviderUnavailable('CoinGecko token market identity is invalid.')
            seen.add(mint)
        return rows, {row['id']:row for row in included if isinstance(row, dict) and isinstance(row.get('id'), str)}

    async def token_info(self, pool):
        return await self.get(f'/onchain/networks/solana/pools/{quote(pool, safe="")}/info', ttl=3600)

    async def candles(self, pool, mint, timeframe):
        interval, aggregate = {'1h':('hour',1), '4h':('hour',4), '1d':('day',1)}[timeframe]
        wanted = 261 if timeframe != '1d' else 221
        rows, before, first = [], None, None
        # The provider caps each request's date range even when limit is larger.
        # Page older real bars; never synthesize missing trading intervals.
        for _ in range(3):
            params = {'aggregate':aggregate, 'limit':wanted-len(rows), 'currency':'usd', 'token':mint, 'include_empty_intervals':'false'}
            if before is not None:
                params['before_timestamp'] = before
            result = await self.get(f'/onchain/networks/solana/pools/{quote(pool,safe="")}/ohlcv/{interval}', params, ttl=300 if timeframe != '1d' else 1800)
            page = result.get('data', {}).get('attributes', {}).get('ohlcv_list')
            if not isinstance(page, list) or any(not isinstance(row, list) or len(row) != 6 for row in page):
                raise ProviderUnavailable('CoinGecko candle response is invalid.')
            if first is None:
                first = result
            elif result.get('meta') != first.get('meta'):
                raise ProviderUnavailable('CoinGecko candle token identity changed between pages.')
            if not page:
                break
            try:
                oldest = min(int(row[0]) for row in page)
            except (ValueError, TypeError):
                raise ProviderUnavailable('CoinGecko candle timestamps are invalid.') from None
            if before is not None and oldest >= before:
                raise ProviderUnavailable('CoinGecko candle pagination did not advance.')
            rows.extend(page)
            if len(rows) >= wanted:
                break
            before = oldest-1
        return {'data':{'attributes':{'ohlcv_list':rows}}, 'meta':(first or {}).get('meta', {})}
