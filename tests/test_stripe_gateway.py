"""Unit tests for StripeGateway catalog parsing and webhook signature verification."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.domain.billing.errors import (
    InvalidWebhookSignatureError,
    PaymentConfigurationError,
    UnknownCreditPackError,
)
from app.domain.billing.gateway import PaymentOutcome, StripeGateway


def _make_stripe_signature(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    signed_payload = f"{ts}.".encode("utf-8") + payload
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


class StripeGatewayTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_list_credit_packs_reads_product_metadata_credits(self) -> None:
        gateway = StripeGateway(
            secret_key="sk_test_123",
            webhook_secret="whsec_test_123",
            pack_keys=("25-credits", "100-credits"),
        )
        fake_prices = [
            {
                "id": "price_100",
                "lookup_key": "100-credits",
                "active": True,
                "type": "one_time",
                "recurring": None,
                "unit_amount": 1900,
                "currency": "USD",
                "product": {
                    "id": "prod_100",
                    "name": "100 Credits",
                    "description": "Pro pack",
                    "active": True,
                    "metadata": {"credits": "100"},
                },
            },
            {
                "id": "price_25",
                "lookup_key": "25-credits",
                "active": True,
                "type": "one_time",
                "recurring": None,
                "unit_amount": 500,
                "currency": "usd",
                "product": {
                    "id": "prod_25",
                    "name": "25 Credits",
                    "description": "Starter pack",
                    "active": True,
                    "metadata": {"credits": "25"},
                },
            },
        ]
        gateway._client = SimpleNamespace(  # type: ignore[assignment]
            v1=SimpleNamespace(
                prices=SimpleNamespace(list_async=AsyncMock(return_value={"data": fake_prices})),
            )
        )

        packs = await gateway.list_credit_packs()

        self.assertEqual([pack.pack_key for pack in packs], ["25-credits", "100-credits"])
        self.assertEqual(packs[0].credits_amount, 25)
        self.assertEqual(packs[0].amount_minor, 500)
        self.assertEqual(packs[0].currency, "usd")
        self.assertEqual(packs[1].credits_amount, 100)
        self.assertEqual(packs[1].currency, "usd")

    async def test_missing_or_invalid_product_metadata_credits_raises(self) -> None:
        gateway = StripeGateway(
            secret_key="sk_test_123",
            webhook_secret="whsec_test_123",
            pack_keys=("25-credits",),
        )
        bad_price = {
            "id": "price_25",
            "lookup_key": "25-credits",
            "active": True,
            "type": "one_time",
            "recurring": None,
            "unit_amount": 500,
            "currency": "usd",
            "product": {
                "id": "prod_25",
                "name": "25 Credits",
                "active": True,
                "metadata": {},
            },
        }
        gateway._client = SimpleNamespace(  # type: ignore[assignment]
            v1=SimpleNamespace(
                prices=SimpleNamespace(list_async=AsyncMock(return_value={"data": [bad_price]})),
            )
        )

        with self.assertRaises(PaymentConfigurationError):
            await gateway.get_credit_pack("25-credits")

    async def test_unknown_pack_key_raises(self) -> None:
        gateway = StripeGateway(
            secret_key="sk_test_123",
            webhook_secret="whsec_test_123",
            pack_keys=("25-credits",),
        )
        with self.assertRaises(UnknownCreditPackError):
            await gateway.get_credit_pack("999-credits")

    def test_parse_webhook_valid_and_invalid_signatures(self) -> None:
        secret = "whsec_test_secret"
        gateway = StripeGateway(
            secret_key="sk_test_123",
            webhook_secret=secret,
            pack_keys=("25-credits",),
        )
        order_id = uuid4()
        payload_dict = {
            "id": "evt_123",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_123",
                    "payment_status": "paid",
                    "payment_intent": "pi_test_123",
                    "customer": "cus_test_123",
                    "metadata": {"order_id": str(order_id)},
                }
            },
        }
        payload = json.dumps(payload_dict).encode("utf-8")
        signature = _make_stripe_signature(payload, secret)

        event = gateway.parse_webhook(payload, signature)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.event_id, "evt_123")
        self.assertEqual(event.order_id, order_id)
        self.assertEqual(event.checkout_session_id, "cs_test_123")
        self.assertEqual(event.payment_intent_id, "pi_test_123")
        self.assertEqual(event.customer_id, "cus_test_123")
        self.assertEqual(event.outcome, PaymentOutcome.PAID)

        with self.assertRaises(InvalidWebhookSignatureError):
            gateway.parse_webhook(payload, _make_stripe_signature(payload, "whsec_wrong"))

    def test_parse_webhook_ignores_unpaid_completed_and_unsupported_events(self) -> None:
        secret = "whsec_test_secret"
        gateway = StripeGateway(
            secret_key="sk_test_123",
            webhook_secret=secret,
            pack_keys=("25-credits",),
        )
        order_id = uuid4()
        unpaid_payload = json.dumps(
            {
                "id": "evt_unpaid",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_test_unpaid",
                        "payment_status": "unpaid",
                        "metadata": {"order_id": str(order_id)},
                    }
                },
            }
        ).encode("utf-8")
        event = gateway.parse_webhook(unpaid_payload, _make_stripe_signature(unpaid_payload, secret))
        self.assertIsNotNone(event)
        assert event is not None
        self.assertIsNone(event.outcome)

        ignored_payload = json.dumps(
            {"id": "evt_other", "type": "customer.created", "data": {"object": {}}}
        ).encode("utf-8")
        self.assertIsNone(
            gateway.parse_webhook(ignored_payload, _make_stripe_signature(ignored_payload, secret))
        )


if __name__ == "__main__":
    unittest.main()
