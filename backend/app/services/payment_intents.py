"""Intent quoting and block-time matching; no on-chain verification or activation yet.

Inject an httpx client rooted at <Supabase URL>/rest/v1/ with backend-only
service-role headers. Stage 2 must use these operations and atomically settle
the matched intent, payment and subscription after on-chain verification.
"""
from datetime import UTC, datetime
from decimal import Decimal
import logging
import secrets
from uuid import UUID

import httpx


logger = logging.getLogger(__name__)
BASE_MICRO_USDC = {"basic_monthly": 9_990_000, "pro_monthly": 19_990_000}


class QuoteUnavailableError(RuntimeError):
    pass


def _amount_text(amount: Decimal) -> str:
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise ValueError("USDC amounts must be positive, finite Decimals")
    if amount != amount.quantize(Decimal("0.000001")):
        raise ValueError("USDC amounts must have at most six decimal places")
    return format(amount, ".6f")


class PaymentIntentService:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def create_intent(self, user_id: str, plan: str, *, max_attempts: int = 32) -> dict:
        if plan not in BASE_MICRO_USDC:
            raise ValueError("Unsupported payment plan")
        owner = str(UUID(user_id))
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")

        response = await self.client.post("rpc/sweep_expired_payment_intents", json={})
        response.raise_for_status()
        for _ in range(max_attempts):
            micros = BASE_MICRO_USDC[plan] + secrets.randbelow(9999) + 1
            quote = f"{micros // 1_000_000}.{micros % 1_000_000:06d}"
            # The service always reserves through the atomic cooldown RPC. It
            # never inserts directly or treats a closed amount as reusable.
            response = await self.client.post("rpc/reserve_payment_intent", json={
                "p_user_id": owner, "p_plan": plan, "p_quoted_amount": quote,
            })
            if response.status_code == 409 and response.json().get("code") == "23505":
                continue
            response.raise_for_status()
            rows = response.json()
            if not isinstance(rows, list) or len(rows) != 1:
                raise RuntimeError("Quote reservation returned an unexpected result")
            return rows[0]
        logger.warning("Payment quote reservation exhausted %s attempts for plan %s", max_attempts, plan)
        raise QuoteUnavailableError("No unique payment quote is available. Try again later.")

    async def match_transfer(self, amount: Decimal, block_timestamp: datetime) -> dict | None:
        if block_timestamp.tzinfo is None or block_timestamp.utcoffset() is None:
            raise ValueError("Block timestamp must include its timezone")
        mined_at = block_timestamp.astimezone(UTC).isoformat()
        response = await self.client.get("payment_intents", params={
            "select": "id,user_id,plan,quoted_amount,status,created_at,expires_at",
            "quoted_amount": f"eq.{_amount_text(amount)}",
            "created_at": f"lte.{mined_at}",
            "expires_at": f"gte.{mined_at}",
            "status": "in.(open,expired)",
            "limit": "2",
        })
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list):
            raise RuntimeError("Intent matching returned an unexpected result")
        # No match or ambiguous historical windows require review. Never choose
        # the newest intent or use the submitter as the beneficiary.
        return rows[0] if len(rows) == 1 else None
