"""Payment intent service tests; no network, secrets, SQLite or trading imports."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

import httpx

from app.services.payment_intents import PaymentIntentService, QuoteUnavailableError


ALICE = "00000000-0000-0000-0000-000000000001"
BOB = "00000000-0000-0000-0000-000000000002"
T = datetime(2026, 11, 30, 12, tzinfo=UTC)


class PaymentIntentTests(unittest.IsolatedAsyncioTestCase):
    async def test_generator_retries_cooldown_reservation_for_every_status(self):
        # The service uses the same atomic reservation path for all history;
        # the SQL tests independently prove the RPC checks every status/24h.
        for status in ("open", "paid", "expired", "cancelled"):
            with self.subTest(status=status):
                reserved = []

                def handler(request):
                    if request.url.path.endswith("/sweep_expired_payment_intents"):
                        return httpx.Response(200, json=1)
                    self.assertEqual(request.url.path, "/rest/v1/rpc/reserve_payment_intent")
                    quote = json.loads(request.content)
                    reserved.append(quote)
                    if len(reserved) == 1:
                        return httpx.Response(409, json={"code": "23505", "message": f"24-hour cooldown ({status})"})
                    return httpx.Response(200, json=[{"id": "new-intent", "user_id": ALICE, "quoted_amount": quote["p_quoted_amount"]}])

                async with httpx.AsyncClient(base_url="https://db.example/rest/v1/", transport=httpx.MockTransport(handler)) as client:
                    with patch("app.services.payment_intents.secrets.randbelow", side_effect=[346, 347]):
                        result = await PaymentIntentService(client).create_intent(ALICE, "pro_monthly")
                self.assertEqual([row["p_quoted_amount"] for row in reserved], ["19.990347", "19.990348"])
                self.assertEqual(result["user_id"], ALICE)
                self.assertTrue(all(row["p_plan"] == "pro_monthly" for row in reserved))

    async def test_generator_reports_exhaustion_without_bypassing_cooldown(self):
        requests = []

        def handler(request):
            requests.append(request.url.path)
            if request.url.path.endswith("/sweep_expired_payment_intents"):
                return httpx.Response(200, json=0)
            return httpx.Response(409, json={"code": "23505"})

        async with httpx.AsyncClient(base_url="https://db.example/rest/v1/", transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(QuoteUnavailableError):
                await PaymentIntentService(client).create_intent(ALICE, "basic_monthly", max_attempts=2)
        self.assertEqual(len(requests), 3)
        self.assertTrue(all(path.endswith(("/sweep_expired_payment_intents", "/reserve_payment_intent")) for path in requests))

    async def test_generator_does_not_hide_database_errors(self):
        def handler(request):
            return httpx.Response(503, json={"message": "database unavailable"})

        async with httpx.AsyncClient(base_url="https://db.example/rest/v1/", transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(httpx.HTTPStatusError):
                await PaymentIntentService(client).create_intent(ALICE, "basic_monthly")

    async def test_historical_match_uses_block_window_not_current_open_intent(self):
        old = {"id": "old", "user_id": ALICE, "status": "expired", "start": T - timedelta(days=2), "end": T - timedelta(days=2) + timedelta(minutes=30)}
        new = {"id": "new", "user_id": BOB, "status": "open", "start": T, "end": T + timedelta(minutes=30)}

        def handler(request):
            params = request.url.params
            self.assertEqual(params["quoted_amount"], "eq.19.990347")
            self.assertEqual(params["status"], "in.(open,expired)")
            self.assertEqual(params["limit"], "2")
            self.assertEqual(params["created_at"][4:], params["expires_at"][4:])
            mined_at = datetime.fromisoformat(params["created_at"][4:])
            rows = [{"id": row["id"], "user_id": row["user_id"], "status": row["status"]}
                    for row in (old, new) if row["start"] <= mined_at <= row["end"]]
            return httpx.Response(200, json=rows)

        async with httpx.AsyncClient(base_url="https://db.example/rest/v1/", transport=httpx.MockTransport(handler)) as client:
            service = PaymentIntentService(client)
            on_time = await service.match_transfer(Decimal("19.990347"), old["start"] + timedelta(minutes=1))
            self.assertEqual(on_time["user_id"], ALICE)
            # A late transfer after the old window and before the new quote
            # matches neither owner. Stage 2 must persist needs_review.
            late = await service.match_transfer(Decimal("19.990347"), old["end"] + timedelta(minutes=1))
            self.assertIsNone(late)

    async def test_ambiguous_history_requires_review(self):
        def handler(request):
            return httpx.Response(200, json=[{"user_id": ALICE}, {"user_id": BOB}])

        async with httpx.AsyncClient(base_url="https://db.example/rest/v1/", transport=httpx.MockTransport(handler)) as client:
            self.assertIsNone(await PaymentIntentService(client).match_transfer(Decimal("9.990347"), T))

    async def test_invalid_input_does_not_contact_database(self):
        def handler(request):
            self.fail("Invalid input must be rejected before network I/O")

        async with httpx.AsyncClient(base_url="https://db.example/rest/v1/", transport=httpx.MockTransport(handler)) as client:
            service = PaymentIntentService(client)
            for amount in (Decimal("NaN"), Decimal("Infinity"), Decimal("0"), Decimal("9.9903471")):
                with self.subTest(amount=amount), self.assertRaises(ValueError):
                    await service.match_transfer(amount, T)
            with self.assertRaises(ValueError):
                await service.match_transfer(Decimal("9.990347"), T.replace(tzinfo=None))
            with self.assertRaises(ValueError):
                await service.create_intent(ALICE, "unsupported_plan")


if __name__ == "__main__":
    unittest.main()
