"""Unit tests for BillingService checkout idempotency, webhook credit settlement, and wallet consumption."""

from __future__ import annotations

import json
import unittest
from uuid import UUID

from advanced_alchemy.base import UUIDv7AuditBase
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import models as m
from app.domain.billing.errors import (
    IdempotencyConflictError,
    InsufficientCreditsError,
    UnknownCreditPackError,
)
from app.domain.billing.gateway import (
    CheckoutSessionResult,
    CheckoutWebhookEvent,
    CreditPack,
    PaymentOutcome,
)
from app.domain.billing.services import BillingService
from app.lib.settings import AppSettings, StripeSettings


class FakePaymentGateway:
    """In-memory PaymentGatewayProtocol stub for deterministic service tests."""

    def __init__(self) -> None:
        self.packs: dict[str, CreditPack] = {
            "25-credits": CreditPack(
                pack_key="25-credits",
                product_id="prod_25",
                name="25 Credits",
                description="Starter pack",
                price_id="price_25",
                credits_amount=25,
                amount_minor=500,
                currency="usd",
            ),
            "100-credits": CreditPack(
                pack_key="100-credits",
                product_id="prod_100",
                name="100 Credits",
                description="Pro pack",
                price_id="price_100",
                credits_amount=100,
                amount_minor=1900,
                currency="usd",
            ),
        }
        self.checkout_calls: int = 0

    async def list_credit_packs(self) -> list[CreditPack]:
        return list(self.packs.values())

    async def get_credit_pack(self, pack_key: str) -> CreditPack:
        if pack_key not in self.packs:
            raise UnknownCreditPackError(f"Unknown credit pack: {pack_key}")
        return self.packs[pack_key]

    async def create_checkout_session(
        self,
        *,
        order_id: UUID,
        user_id: UUID,
        price_id: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        customer_id: str | None = None,
        customer_email: str | None = None,
    ) -> CheckoutSessionResult:
        _ = (user_id, price_id, idempotency_key, success_url, cancel_url, customer_id, customer_email)
        self.checkout_calls += 1
        session_id = f"cs_test_{self.checkout_calls}"
        return CheckoutSessionResult(
            session_id=session_id,
            url=f"https://checkout.stripe.com/c/pay/{session_id}?order={order_id}",
        )

    def parse_webhook(self, payload: bytes, signature: str) -> CheckoutWebhookEvent | None:
        _ = signature
        raw = json.loads(payload.decode("utf-8"))
        outcome_raw = raw.get("outcome")
        return CheckoutWebhookEvent(
            event_id=raw["event_id"],
            event_type=raw["event_type"],
            order_id=UUID(raw["order_id"]),
            checkout_session_id=raw["checkout_session_id"],
            payment_intent_id=raw.get("payment_intent_id"),
            customer_id=raw.get("customer_id"),
            outcome=PaymentOutcome(outcome_raw) if outcome_raw is not None else None,
        )


class BillingServiceTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(UUIDv7AuditBase.metadata.create_all)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.session: AsyncSession = self.session_factory()
        self.user = m.User(email="buyer@example.com", name="Buyer")
        self.session.add(self.user)
        await self.session.commit()
        await self.session.refresh(self.user)

        self.gateway = FakePaymentGateway()
        self.service = BillingService(
            session=self.session,
            gateway=self.gateway,
            stripe_settings=StripeSettings(
                SECRET_KEY="sk_test_fake",
                WEBHOOK_SECRET="whsec_fake",
                CREDIT_PACK_KEYS=["25-credits", "100-credits"],
            ),
            app_settings=AppSettings(URL="http://localhost:8000"),
        )

    async def asyncTearDown(self) -> None:
        await self.session.close()
        await self.engine.dispose()

    async def test_checkout_idempotency_and_conflict(self) -> None:
        order1, url1 = await self.service.create_checkout(
            user=self.user,
            idempotency_key="idem-1",
            pack_key="25-credits",
        )
        order2, url2 = await self.service.create_checkout(
            user=self.user,
            idempotency_key="idem-1",
            pack_key="25-credits",
        )
        self.assertEqual(order1.id, order2.id)
        self.assertEqual(url1, url2)
        self.assertEqual(order1.credits_amount, 25)
        self.assertEqual(self.gateway.checkout_calls, 1)

        with self.assertRaises(IdempotencyConflictError):
            await self.service.create_checkout(
                user=self.user,
                idempotency_key="idem-1",
                pack_key="100-credits",
            )

    async def test_webhook_credits_user_wallet_exactly_once(self) -> None:
        order, _ = await self.service.create_checkout(
            user=self.user,
            idempotency_key="idem-topup",
            pack_key="100-credits",
        )
        assert order.stripe_checkout_session_id is not None

        payload = json.dumps(
            {
                "event_id": "evt_paid_1",
                "event_type": "checkout.session.completed",
                "order_id": str(order.id),
                "checkout_session_id": order.stripe_checkout_session_id,
                "payment_intent_id": "pi_123",
                "customer_id": "cus_abc",
                "outcome": "paid",
            }
        ).encode("utf-8")

        # Deliver the same event twice and also a second distinct paid event for the same order.
        await self.service.handle_webhook(payload=payload, signature="sig")
        await self.service.handle_webhook(payload=payload, signature="sig")

        second_paid_payload = json.dumps(
            {
                "event_id": "evt_paid_2",
                "event_type": "checkout.session.async_payment_succeeded",
                "order_id": str(order.id),
                "checkout_session_id": order.stripe_checkout_session_id,
                "payment_intent_id": "pi_123",
                "customer_id": "cus_abc",
                "outcome": "paid",
            }
        ).encode("utf-8")
        await self.service.handle_webhook(payload=second_paid_payload, signature="sig")

        refreshed_order = await self.service.get_user_order(user_id=self.user.id, order_id=order.id)
        self.assertEqual(refreshed_order.status, m.PaymentOrderStatus.PAID.value)
        self.assertIsNotNone(refreshed_order.paid_at)
        self.assertIsNotNone(refreshed_order.credited_at)

        wallet = await self.service.get_or_create_wallet(self.user.id)
        self.assertEqual(wallet.balance, 100)
        self.assertEqual(wallet.stripe_customer_id, "cus_abc")

        ledger_count = await self.session.scalar(
            select(func.count()).select_from(m.CreditLedger).where(m.CreditLedger.user_id == self.user.id)
        )
        self.assertEqual(ledger_count, 1)

    async def test_expired_webhook_does_not_override_paid_order(self) -> None:
        order, _ = await self.service.create_checkout(
            user=self.user,
            idempotency_key="idem-race",
            pack_key="25-credits",
        )
        assert order.stripe_checkout_session_id is not None

        paid_payload = json.dumps(
            {
                "event_id": "evt_paid_first",
                "event_type": "checkout.session.completed",
                "order_id": str(order.id),
                "checkout_session_id": order.stripe_checkout_session_id,
                "outcome": "paid",
            }
        ).encode("utf-8")
        expired_payload = json.dumps(
            {
                "event_id": "evt_expired_late",
                "event_type": "checkout.session.expired",
                "order_id": str(order.id),
                "checkout_session_id": order.stripe_checkout_session_id,
                "outcome": "canceled",
            }
        ).encode("utf-8")

        await self.service.handle_webhook(payload=paid_payload, signature="sig")
        await self.service.handle_webhook(payload=expired_payload, signature="sig")

        refreshed = await self.service.get_user_order(user_id=self.user.id, order_id=order.id)
        self.assertEqual(refreshed.status, m.PaymentOrderStatus.PAID.value)

    async def test_consume_credits_is_idempotent_and_checks_balance(self) -> None:
        order, _ = await self.service.create_checkout(
            user=self.user,
            idempotency_key="idem-consume-topup",
            pack_key="25-credits",
        )
        assert order.stripe_checkout_session_id is not None
        paid_payload = json.dumps(
            {
                "event_id": "evt_paid_for_consume",
                "event_type": "checkout.session.completed",
                "order_id": str(order.id),
                "checkout_session_id": order.stripe_checkout_session_id,
                "outcome": "paid",
            }
        ).encode("utf-8")
        await self.service.handle_webhook(payload=paid_payload, signature="sig")

        entry1 = await self.service.consume_credits(
            user_id=self.user.id,
            amount=10,
            idempotency_key="consume:job:1",
            description="Run AI task",
        )
        entry2 = await self.service.consume_credits(
            user_id=self.user.id,
            amount=10,
            idempotency_key="consume:job:1",
            description="Run AI task",
        )
        self.assertEqual(entry1.id, entry2.id)
        self.assertEqual(entry1.balance_after, 15)

        wallet = await self.service.get_or_create_wallet(self.user.id)
        self.assertEqual(wallet.balance, 15)

        with self.assertRaises(InsufficientCreditsError):
            await self.service.consume_credits(
                user_id=self.user.id,
                amount=20,
                idempotency_key="consume:job:2",
            )


if __name__ == "__main__":
    unittest.main()
