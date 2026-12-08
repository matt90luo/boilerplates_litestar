"""Billing orchestration service for Stripe Checkout, webhooks, and user credit wallets."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

import structlog
from advanced_alchemy.exceptions import NotFoundError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.db import models as m
from app.domain.billing.errors import (
    IdempotencyConflictError,
    InsufficientCreditsError,
    InvalidPaymentEventError,
    PaymentConfigurationError,
    PaymentProviderError,
    UnknownCreditPackError,
)
from app.domain.billing.gateway import CreditPack, PaymentGatewayProtocol, PaymentOutcome

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.lib.settings import AppSettings, StripeSettings

logger = structlog.get_logger(__name__)

_MAX_IDEMPOTENCY_KEY_LENGTH = 255


def _dialect_insert(session: AsyncSession, model: type[Any]) -> Any:
    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "postgresql"
    if dialect_name == "sqlite":
        return sqlite_insert(model)
    return pg_insert(model)


def _supports_for_update(session: AsyncSession) -> bool:
    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "postgresql"
    return dialect_name != "sqlite"


class BillingService:
    """Handles Stripe credit pack catalog, checkout creation, webhook settlement, and credit wallets."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        gateway: PaymentGatewayProtocol,
        stripe_settings: StripeSettings,
        app_settings: AppSettings,
    ) -> None:
        self._session = session
        self._gateway = gateway
        self._stripe_settings = stripe_settings
        self._app_settings = app_settings

    async def list_credit_packs(self) -> list[CreditPack]:
        """List available one-time credit packs from Stripe."""
        try:
            return await self._gateway.list_credit_packs()
        except PaymentConfigurationError:
            raise
        except Exception as exc:
            raise PaymentProviderError("Unable to retrieve Stripe credit packs") from exc

    async def get_or_create_wallet(self, user_id: UUID) -> m.CreditWallet:
        """Return the user's credit wallet, initializing it with zero balance if absent."""
        wallet = await self._ensure_wallet(user_id, for_update=False)
        await self._session.commit()
        return wallet

    async def get_user_order(self, *, user_id: UUID, order_id: UUID) -> m.PaymentOrder:
        """Fetch a single order owned by ``user_id``."""
        order = await self._session.scalar(
            select(m.PaymentOrder).where(
                m.PaymentOrder.id == order_id,
                m.PaymentOrder.user_id == user_id,
            )
        )
        if order is None:
            raise NotFoundError(f"Payment order {order_id} was not found")
        return order

    async def create_checkout(
        self,
        *,
        user: m.User,
        idempotency_key: str,
        pack_key: str,
    ) -> tuple[m.PaymentOrder, str]:
        """Idempotently create a pending order and return a hosted Stripe Checkout URL."""
        normalized_key = idempotency_key.strip()
        if not normalized_key or len(normalized_key) > _MAX_IDEMPOTENCY_KEY_LENGTH:
            raise IdempotencyConflictError("Idempotency-Key must be between 1 and 255 characters")

        try:
            pack = await self._gateway.get_credit_pack(pack_key)
        except (PaymentConfigurationError, UnknownCreditPackError):
            raise
        except Exception as exc:
            raise PaymentProviderError("Unable to resolve Stripe credit pack") from exc

        order = await self._create_or_get_order(
            user_id=user.id,
            idempotency_key=normalized_key,
            pack=pack,
        )
        if order.pack_key != pack.pack_key or order.stripe_price_id != pack.price_id:
            raise IdempotencyConflictError(
                "Idempotency-Key is already associated with a different credit pack"
            )
        if order.checkout_url:
            return order, order.checkout_url

        wallet = await self._session.scalar(select(m.CreditWallet).where(m.CreditWallet.user_id == user.id))
        success_url = self._stripe_settings.resolve_success_url(self._app_settings.URL, order.id)
        cancel_url = self._stripe_settings.resolve_cancel_url(self._app_settings.URL, order.id)

        try:
            checkout_session = await self._gateway.create_checkout_session(
                order_id=order.id,
                user_id=user.id,
                price_id=order.stripe_price_id,
                idempotency_key=f"checkout:{order.id}",
                success_url=success_url,
                cancel_url=cancel_url,
                customer_id=wallet.stripe_customer_id if wallet is not None else None,
                customer_email=user.email,
            )
        except PaymentConfigurationError:
            raise
        except Exception as exc:
            raise PaymentProviderError("Unable to create a Stripe Checkout Session") from exc

        if order.stripe_checkout_session_id and order.stripe_checkout_session_id != checkout_session.session_id:
            raise IdempotencyConflictError("Order is already linked to a different Stripe Checkout Session")

        order.stripe_checkout_session_id = checkout_session.session_id
        order.checkout_url = checkout_session.url
        await self._session.commit()
        await self._session.refresh(order)
        return order, checkout_session.url

    async def handle_webhook(self, *, payload: bytes, signature: str) -> None:
        """Verify and idempotently process a Stripe Checkout webhook event."""
        event = self._gateway.parse_webhook(payload, signature)
        if event is None:
            return

        stmt = select(m.PaymentOrder).where(m.PaymentOrder.id == event.order_id)
        if _supports_for_update(self._session):
            stmt = stmt.with_for_update()
        order = await self._session.scalar(stmt)
        if order is None:
            raise InvalidPaymentEventError("Stripe event refers to an unknown payment order")
        if (
            order.stripe_checkout_session_id
            and order.stripe_checkout_session_id != event.checkout_session_id
        ):
            raise InvalidPaymentEventError("Stripe Checkout Session does not match the payment order")

        now = datetime.now(UTC)
        is_new_event = await self._record_webhook_event_if_new(
            event_id=event.event_id,
            event_type=event.event_type,
            order_id=order.id,
            processed_at=now,
        )
        if not is_new_event:
            await self._session.commit()
            return

        if not order.stripe_checkout_session_id:
            order.stripe_checkout_session_id = event.checkout_session_id
        if event.payment_intent_id and not order.stripe_payment_intent_id:
            order.stripe_payment_intent_id = event.payment_intent_id

        if event.outcome is PaymentOutcome.PAID:
            order.status = m.PaymentOrderStatus.PAID.value
            if order.paid_at is None:
                order.paid_at = now
            if order.credited_at is None:
                await self._credit_order_topup(
                    order=order,
                    now=now,
                    stripe_customer_id=event.customer_id,
                )
        elif event.outcome is PaymentOutcome.FAILED:
            if order.status == m.PaymentOrderStatus.PENDING.value:
                order.status = m.PaymentOrderStatus.FAILED.value
        elif event.outcome is PaymentOutcome.CANCELED:
            if order.status == m.PaymentOrderStatus.PENDING.value:
                order.status = m.PaymentOrderStatus.CANCELED.value

        await self._session.commit()
        await logger.ainfo(
            "Processed Stripe webhook event",
            stripe_event_id=event.event_id,
            stripe_event_type=event.event_type,
            order_id=str(order.id),
            order_status=order.status,
            credited=order.credited_at is not None,
        )

    async def consume_credits(
        self,
        *,
        user_id: UUID,
        amount: int,
        idempotency_key: str,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> m.CreditLedger:
        """Atomically deduct credits from a user's wallet with idempotency protection."""
        if amount <= 0:
            raise ValueError("Credit consumption amount must be greater than zero")

        existing = await self._session.scalar(
            select(m.CreditLedger).where(m.CreditLedger.idempotency_key == idempotency_key)
        )
        if existing is not None:
            if existing.user_id != user_id or existing.delta != -amount:
                raise IdempotencyConflictError("Idempotency key already used for a different credit operation")
            return existing

        wallet = await self._ensure_wallet(user_id, for_update=True)
        if wallet.balance < amount:
            raise InsufficientCreditsError(
                f"Insufficient credits: required {amount}, available {wallet.balance}"
            )

        wallet.balance -= amount
        entry = m.CreditLedger(
            user_id=user_id,
            wallet_id=wallet.id,
            entry_type=m.CreditLedgerEntryType.CONSUME.value,
            delta=-amount,
            balance_after=wallet.balance,
            idempotency_key=idempotency_key,
            description=description,
            metadata_json=metadata,
        )
        self._session.add(entry)
        await self._session.commit()
        await self._session.refresh(entry)
        return entry

    async def _create_or_get_order(
        self,
        *,
        user_id: UUID,
        idempotency_key: str,
        pack: CreditPack,
    ) -> m.PaymentOrder:
        insert_stmt = (
            _dialect_insert(self._session, m.PaymentOrder)
            .values(
                user_id=user_id,
                idempotency_key=idempotency_key,
                pack_key=pack.pack_key,
                stripe_product_id=pack.product_id,
                stripe_price_id=pack.price_id,
                credits_amount=pack.credits_amount,
                amount_minor=pack.amount_minor,
                currency=pack.currency,
                status=m.PaymentOrderStatus.PENDING.value,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "idempotency_key"])
        )
        await self._session.execute(insert_stmt)
        await self._session.commit()

        order = await self._session.scalar(
            select(m.PaymentOrder).where(
                m.PaymentOrder.user_id == user_id,
                m.PaymentOrder.idempotency_key == idempotency_key,
            )
        )
        if order is None:
            raise RuntimeError("Payment order could not be persisted")
        return order

    async def _record_webhook_event_if_new(
        self,
        *,
        event_id: str,
        event_type: str,
        order_id: UUID,
        processed_at: datetime,
    ) -> bool:
        insert_stmt = (
            _dialect_insert(self._session, m.StripeWebhookEvent)
            .values(
                event_id=event_id,
                event_type=event_type,
                order_id=order_id,
                processed_at=processed_at,
            )
            .on_conflict_do_nothing(index_elements=["event_id"])
        )
        result = await self._session.execute(insert_stmt)
        return bool(result.rowcount and result.rowcount == 1)

    async def _ensure_wallet(self, user_id: UUID, *, for_update: bool) -> m.CreditWallet:
        insert_stmt = (
            _dialect_insert(self._session, m.CreditWallet)
            .values(user_id=user_id, balance=0)
            .on_conflict_do_nothing(index_elements=["user_id"])
        )
        await self._session.execute(insert_stmt)
        stmt = select(m.CreditWallet).where(m.CreditWallet.user_id == user_id)
        if for_update and _supports_for_update(self._session):
            stmt = stmt.with_for_update()
        wallet = await self._session.scalar(stmt)
        if wallet is None:
            raise RuntimeError(f"Credit wallet for user {user_id} could not be initialized")
        return wallet

    async def _credit_order_topup(
        self,
        *,
        order: m.PaymentOrder,
        now: datetime,
        stripe_customer_id: str | None,
    ) -> None:
        ledger_key = f"order:{order.id}:topup"
        existing_ledger = await self._session.scalar(
            select(m.CreditLedger).where(m.CreditLedger.idempotency_key == ledger_key)
        )
        if existing_ledger is not None:
            order.credited_at = order.credited_at or now
            return

        wallet = await self._ensure_wallet(order.user_id, for_update=True)
        wallet.balance += order.credits_amount
        if stripe_customer_id and not wallet.stripe_customer_id:
            wallet.stripe_customer_id = stripe_customer_id

        ledger_entry = m.CreditLedger(
            user_id=order.user_id,
            wallet_id=wallet.id,
            entry_type=m.CreditLedgerEntryType.TOPUP.value,
            delta=order.credits_amount,
            balance_after=wallet.balance,
            idempotency_key=ledger_key,
            order_id=order.id,
            description=f"Purchased {order.pack_key} ({order.credits_amount} credits)",
            metadata_json={
                "pack_key": order.pack_key,
                "stripe_product_id": order.stripe_product_id,
                "stripe_price_id": order.stripe_price_id,
                "stripe_checkout_session_id": order.stripe_checkout_session_id,
            },
        )
        self._session.add(ledger_entry)
        order.credited_at = now
