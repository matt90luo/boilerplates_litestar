"""Billing, credit wallet, ledger, and Stripe webhook ORM models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID

from advanced_alchemy.base import UUIDv7AuditBase
from advanced_alchemy.types import DateTimeUTC, JsonB
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from app.db.models._user import User


class PaymentOrderStatus(StrEnum):
    """Lifecycle states of a one-time Stripe Checkout credit top-up order."""

    PENDING = "pending"
    PAID = "paid"
    FAILED = "failed"
    CANCELED = "canceled"


class CreditLedgerEntryType(StrEnum):
    """Types of append-only credit ledger entries."""

    TOPUP = "topup"
    CONSUME = "consume"
    ADJUSTMENT = "adjustment"


class CreditWallet(UUIDv7AuditBase):
    """Per-user credit balance wallet."""

    __tablename__ = "credit_wallet"
    __table_args__ = (
        CheckConstraint("balance >= 0", name="ck_credit_wallet_balance_non_negative"),
        {"comment": "Per-user credit wallet balances"},
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    balance: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True, default=None)

    user: Mapped[User] = relationship(lazy="noload", viewonly=True)


class PaymentOrder(UUIDv7AuditBase):
    """One-time Stripe Checkout order for purchasing credits."""

    __tablename__ = "payment_order"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_payment_order_user_idempotency"),
        CheckConstraint("credits_amount > 0", name="ck_payment_order_credits_positive"),
        CheckConstraint("amount_minor > 0", name="ck_payment_order_amount_positive"),
        Index("ix_payment_order_user_created", "user_id", "created_at"),
        {"comment": "One-time Stripe Checkout orders for credit top-ups"},
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user_account.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    pack_key: Mapped[str] = mapped_column(String(64), nullable=False)
    stripe_product_id: Mapped[str] = mapped_column(String(255), nullable=False)
    stripe_price_id: Mapped[str] = mapped_column(String(255), nullable=False)
    credits_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        default=PaymentOrderStatus.PENDING.value,
        index=True,
        nullable=False,
    )
    stripe_checkout_session_id: Mapped[str | None] = mapped_column(
        String(255),
        unique=True,
        nullable=True,
        default=None,
    )
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(
        String(255),
        index=True,
        nullable=True,
        default=None,
    )
    checkout_url: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    paid_at: Mapped[datetime | None] = mapped_column(DateTimeUTC(timezone=True), nullable=True, default=None)
    credited_at: Mapped[datetime | None] = mapped_column(DateTimeUTC(timezone=True), nullable=True, default=None)

    user: Mapped[User] = relationship(lazy="noload", viewonly=True)


class CreditLedger(UUIDv7AuditBase):
    """Immutable append-only credit transaction ledger."""

    __tablename__ = "credit_ledger"
    __table_args__ = (
        Index("ix_credit_ledger_user_created", "user_id", "created_at"),
        {"comment": "Immutable append-only credit balance ledger"},
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user_account.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    wallet_id: Mapped[UUID] = mapped_column(
        ForeignKey("credit_wallet.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    entry_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    delta: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("payment_order.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
        default=None,
    )
    description: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JsonB, nullable=True, default=None)

    wallet: Mapped[CreditWallet] = relationship(lazy="noload", viewonly=True)
    order: Mapped[PaymentOrder | None] = relationship(lazy="noload", viewonly=True)


class StripeWebhookEvent(UUIDv7AuditBase):
    """Deduplication log of processed Stripe webhook events."""

    __tablename__ = "stripe_webhook_event"
    __table_args__ = {"comment": "Processed Stripe webhook events for idempotency"}

    event_id: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    order_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("payment_order.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
        default=None,
    )
    processed_at: Mapped[datetime] = mapped_column(DateTimeUTC(timezone=True), nullable=False)

    order: Mapped[PaymentOrder | None] = relationship(lazy="noload", viewonly=True)
