from datetime import UTC, datetime
import math

import httpx


def subscription_active(profile: dict) -> bool:
    expires_at = profile.get('subscription_expires_at')
    expiry = datetime.fromisoformat(expires_at.replace('Z', '+00:00')) if expires_at else None
    return profile.get('subscription_status') == 'active' and expiry is not None and expiry > datetime.now(UTC)


class PaymentStore:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def rpc(self, name: str, payload: dict):
        response = await self.client.post(f'rpc/{name}', json=payload)
        response.raise_for_status()
        return response.json() if response.content else None

    async def query(self, table: str, params: dict) -> list[dict]:
        response = await self.client.get(table, params=params)
        response.raise_for_status()
        return response.json()

    async def by_hash(self, tx_hash: str) -> dict | None:
        rows = await self.query('payments', {'select': '*', 'transaction_hash': f'eq.{tx_hash}', 'limit': '1'})
        return rows[0] if rows else None

    async def by_id(self, payment_id: str) -> dict | None:
        rows = await self.query('payments', {'select': '*', 'id': f'eq.{payment_id}', 'limit': '1'})
        return rows[0] if rows else None

    async def decide(self, payload: dict) -> dict:
        row = await self.rpc('record_payment_decision', payload)
        # PostgREST exposes a composite return as an object (older versions may
        # wrap it in an array). Neither form should leak internal schema errors.
        if isinstance(row, list) and len(row) == 1:
            row = row[0]
        if not isinstance(row, dict) or not row.get('id'):
            raise ValueError('Unexpected settlement response')
        return row

    async def plan(self, user_id: str) -> dict:
        rows = await self.query('profiles', {'select': 'plan,subscription_status,subscription_expires_at,telegram_chat_id',
                                            'id': f'eq.{user_id}', 'limit': '1'})
        row = rows[0] if rows else {}
        expires_at = row.get('subscription_expires_at')
        expiry = datetime.fromisoformat(expires_at.replace('Z', '+00:00')) if expires_at else None
        now = datetime.now(UTC)
        active = subscription_active(row)
        status = 'active' if active else ('expired' if row.get('subscription_status') in {'active', 'expired'} else 'free')
        return {'plan': row.get('plan'), 'status': status, 'expires_at': expires_at,
                'days_left': max(0, math.ceil((expiry - now).total_seconds() / 86400)) if active else 0,
                'telegram_linked': bool(row.get('telegram_chat_id'))}
