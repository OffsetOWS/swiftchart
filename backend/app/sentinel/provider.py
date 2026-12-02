"""CoinGecko Pro transport. Errors deliberately exclude headers, URLs and bodies."""
import asyncio
from email.utils import parsedate_to_datetime
import json
import time
from urllib.parse import quote

import httpx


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

    async def get(self, path, params=None, ttl=300):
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
                    if not isinstance(payload, dict) or 'data' not in payload:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise ProviderUnavailable("CoinGecko returned an invalid response.") from None
                await asyncio.to_thread(self.store.cache, cache_key, payload, ttl)
                return payload

    async def discover(self):
        pools, included, pages = {}, {}, 0
        # Two rankings reduce the bias of a liquidity-only sample. Coverage remains explicitly bounded.
        for sort in ('reserve_in_usd_desc', 'h24_volume_usd_desc'):
            for page in range(1, self.settings.sentinel_pages_per_sort+1):
                result = await self.get('/onchain/pools/megafilter', {'networks':'solana', 'sort':sort, 'page':page, 'include':'base_token,quote_token,dex,network'})
                rows = result.get('data')
                if not isinstance(rows, list):
                    raise ProviderUnavailable("CoinGecko discovery response is invalid.")
                pages += 1
                for row in rows:
                    if row.get('relationships', {}).get('network', {}).get('data', {}).get('id') != 'solana':
                        raise ProviderUnavailable("CoinGecko returned a pool outside Solana.")
                    pools[row['id']] = row
                included.update({row['id']: row for row in result.get('included', [])})
                if len(rows) < 20:
                    break
        return list(pools.values()), included, pages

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
