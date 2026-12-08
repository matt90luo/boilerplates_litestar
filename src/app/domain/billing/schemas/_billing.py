"""Billing API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

import msgspec

from app.lib.schema import CamelizedBaseStruct

PackKey = Annotated[str, msgspec.Meta(min_length=1, max_length=64, description="Stripe Price lookup key")]


class CreditPackSchema(CamelizedBaseStruct):
    """Purchasable one-time credit pack."""

    pack_key: str
    product_id: str
    name: str
    description: str | None
    price_id: str
    credits_amount: int
    amount_minor: int
    currency: str


class CheckoutCreate(CamelizedBaseStruct):
    """Request body to start a one-time Stripe Checkout session."""

    pack_key: PackKey


class PaymentOrderSchema(CamelizedBaseStruct):
    """User payment order representation."""

    id: UUID
    pack_key: str
    stripe_product_id: str
    stripe_price_id: str
    credits_amount: int
    amount_minor: int
    currency: str
    status: str
    stripe_checkout_session_id: str | None = None
    paid_at: datetime | None = None
    credited_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CheckoutResponse(CamelizedBaseStruct):
    """Checkout creation response containing the order and hosted Stripe URL."""

    order: PaymentOrderSchema
    checkout_url: str


class CreditWalletSchema(CamelizedBaseStruct):
    """Personal credit wallet balance summary."""

    user_id: UUID
    balance: int
    updated_at: datetime


class CreditLedgerEntrySchema(CamelizedBaseStruct):
    """Single immutable credit ledger transaction."""

    id: UUID
    entry_type: str
    delta: int
    balance_after: int
    order_id: UUID | None = None
    description: str | None = None
    metadata_json: dict[str, Any] | None = None
    created_at: datetime | None = None


class WebhookAck(CamelizedBaseStruct):
    """Standard acknowledgement returned to Stripe webhooks."""

    received: bool = True
