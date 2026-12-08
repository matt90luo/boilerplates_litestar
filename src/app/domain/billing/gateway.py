"""Stripe payment gateway adapter using the official async StripeClient."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

import stripe

from app.domain.billing.errors import (
    InvalidPaymentEventError,
    InvalidWebhookSignatureError,
    PaymentConfigurationError,
    UnknownCreditPackError,
)


class PaymentOutcome(StrEnum):
    """Normalized payment outcome derived from a Stripe Checkout webhook event."""

    PAID = "paid"
    FAILED = "failed"
    CANCELED = "canceled"


@dataclass(frozen=True, slots=True)
class CreditPack:
    """One-time credit pack resolved from a Stripe Price and its Product metadata."""

    pack_key: str
    product_id: str
    name: str
    description: str | None
    price_id: str
    credits_amount: int
    amount_minor: int
    currency: str


@dataclass(frozen=True, slots=True)
class CheckoutSessionResult:
    """Stripe Checkout Session identifier and hosted checkout URL."""

    session_id: str
    url: str


@dataclass(frozen=True, slots=True)
class CheckoutWebhookEvent:
    """Normalized Stripe Checkout webhook event relevant to an order."""

    event_id: str
    event_type: str
    order_id: UUID
    checkout_session_id: str
    payment_intent_id: str | None
    customer_id: str | None
    outcome: PaymentOutcome | None


@runtime_checkable
class PaymentGatewayProtocol(Protocol):
    """Protocol for Stripe payment operations to allow clean unit testing."""

    async def list_credit_packs(self) -> list[CreditPack]: ...

    async def get_credit_pack(self, pack_key: str) -> CreditPack: ...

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
    ) -> CheckoutSessionResult: ...

    def parse_webhook(self, payload: bytes, signature: str) -> CheckoutWebhookEvent | None: ...


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _parse_product_credits(product: Any, lookup_key: str) -> int:
    metadata = _field(product, "metadata") or {}
    raw_credits = _field(metadata, "credits")
    if raw_credits is None or isinstance(raw_credits, bool):
        raise PaymentConfigurationError(
            f"Stripe Product for lookup key {lookup_key} is missing integer metadata['credits']"
        )
    try:
        credits_amount = int(str(raw_credits).strip())
    except ValueError as exc:
        raise PaymentConfigurationError(
            f"Stripe Product metadata['credits'] for lookup key {lookup_key} must be a positive integer"
        ) from exc
    if credits_amount <= 0:
        raise PaymentConfigurationError(
            f"Stripe Product metadata['credits'] for lookup key {lookup_key} must be greater than zero"
        )
    return credits_amount


class StripeGateway:
    """Async Stripe Checkout and webhook verification adapter."""

    _SUPPORTED_WEBHOOK_EVENTS = frozenset(
        {
            "checkout.session.completed",
            "checkout.session.async_payment_succeeded",
            "checkout.session.async_payment_failed",
            "checkout.session.expired",
        }
    )

    def __init__(
        self,
        *,
        secret_key: str,
        webhook_secret: str,
        pack_keys: tuple[str, ...],
    ) -> None:
        self._secret_key = secret_key
        self._webhook_secret = webhook_secret
        self._pack_keys = pack_keys
        self._client = stripe.StripeClient(secret_key) if secret_key else None

    @property
    def pack_keys(self) -> tuple[str, ...]:
        """Configured Stripe Price lookup keys."""
        return self._pack_keys

    def _require_api_configuration(self) -> stripe.StripeClient:
        if self._client is None:
            raise PaymentConfigurationError("STRIPE_SECRET_KEY is not configured")
        return self._client

    async def _list_prices(self, lookup_keys: tuple[str, ...]) -> list[Any]:
        client = self._require_api_configuration()
        if not lookup_keys:
            raise PaymentConfigurationError("STRIPE_CREDIT_PACK_KEYS is not configured")
        result = await client.v1.prices.list_async(
            {
                "lookup_keys": list(lookup_keys),
                "active": True,
                "type": "one_time",
                "expand": ["data.product"],
                "limit": len(lookup_keys),
            }
        )
        return list(_field(result, "data", []) or [])

    async def _resolve_product(self, product_ref: Any) -> Any:
        if isinstance(product_ref, str):
            client = self._require_api_configuration()
            return await client.v1.products.retrieve_async(product_ref)
        return product_ref

    async def _to_credit_pack(self, price: Any, expected_pack_key: str) -> CreditPack:
        price_id = _field(price, "id")
        lookup_key = _field(price, "lookup_key")
        if not isinstance(price_id, str) or lookup_key != expected_pack_key:
            raise PaymentConfigurationError(
                f"Stripe returned an invalid Price for lookup key {expected_pack_key}"
            )
        if _field(price, "active") is not True:
            raise PaymentConfigurationError(f"Stripe Price {lookup_key} must be active")
        if _field(price, "type") == "recurring" or _field(price, "recurring") is not None:
            raise PaymentConfigurationError(f"Stripe Price {lookup_key} must be a one-time Price")

        amount = _field(price, "unit_amount")
        currency = _field(price, "currency")
        if not isinstance(amount, int) or amount <= 0:
            raise PaymentConfigurationError(f"Stripe Price {lookup_key} must have a positive fixed amount")
        if (
            not isinstance(currency, str)
            or len(currency) != 3
            or not currency.isascii()
            or not currency.isalpha()
        ):
            raise PaymentConfigurationError(f"Stripe Price {lookup_key} must have a three-letter currency")

        product = await self._resolve_product(_field(price, "product"))
        product_id = _field(product, "id")
        if not isinstance(product_id, str) or not product_id:
            raise PaymentConfigurationError(f"Unable to resolve the Product for lookup key {lookup_key}")
        if _field(product, "active") is False:
            raise PaymentConfigurationError(f"Stripe Product for lookup key {lookup_key} must be active")

        credits_amount = _parse_product_credits(product, lookup_key)
        return CreditPack(
            pack_key=lookup_key,
            product_id=product_id,
            name=_field(product, "name") or lookup_key,
            description=_field(product, "description"),
            price_id=price_id,
            credits_amount=credits_amount,
            amount_minor=amount,
            currency=currency.lower(),
        )

    async def list_credit_packs(self) -> list[CreditPack]:
        """List all configured active one-time credit packs in configured order."""
        prices = await self._list_prices(self._pack_keys)
        by_key: dict[str, CreditPack] = {}
        for price in prices:
            lookup_key = _field(price, "lookup_key")
            if lookup_key not in self._pack_keys:
                continue
            if lookup_key in by_key:
                raise PaymentConfigurationError(f"Multiple active Stripe Prices use lookup key {lookup_key}")
            by_key[lookup_key] = await self._to_credit_pack(price, lookup_key)

        missing = [key for key in self._pack_keys if key not in by_key]
        if missing:
            raise PaymentConfigurationError(
                "Missing active one-time Stripe Price for lookup keys: " + ", ".join(missing)
            )
        return [by_key[key] for key in self._pack_keys]

    async def get_credit_pack(self, pack_key: str) -> CreditPack:
        """Resolve a single configured credit pack by its Stripe Price lookup key."""
        if pack_key not in self._pack_keys:
            raise UnknownCreditPackError(f"Unknown credit pack: {pack_key}")
        prices = await self._list_prices((pack_key,))
        if not prices:
            raise PaymentConfigurationError(f"No active one-time Stripe Price found for lookup key {pack_key}")
        if len(prices) > 1:
            raise PaymentConfigurationError(f"Multiple active Stripe Prices use lookup key {pack_key}")
        return await self._to_credit_pack(prices[0], pack_key)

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
        """Create a hosted one-time Stripe Checkout Session for an order."""
        client = self._require_api_configuration()
        params: dict[str, Any] = {
            "mode": "payment",
            "line_items": [{"price": price_id, "quantity": 1}],
            "success_url": success_url,
            "cancel_url": cancel_url,
            "client_reference_id": str(order_id),
            "metadata": {
                "order_id": str(order_id),
                "user_id": str(user_id),
            },
        }
        if customer_id:
            params["customer"] = customer_id
        elif customer_email:
            params["customer_email"] = customer_email

        session = await client.v1.checkout.sessions.create_async(
            params,  # type: ignore[arg-type]
            {"idempotency_key": idempotency_key},
        )
        session_id = _field(session, "id")
        session_url = _field(session, "url")
        if not isinstance(session_id, str) or not isinstance(session_url, str) or not session_url:
            raise PaymentConfigurationError("Stripe did not return a Checkout URL")
        return CheckoutSessionResult(session_id=session_id, url=session_url)

    def parse_webhook(self, payload: bytes, signature: str) -> CheckoutWebhookEvent | None:
        """Verify Stripe webhook signature and normalize supported Checkout Session events."""
        if not self._webhook_secret:
            raise PaymentConfigurationError("STRIPE_WEBHOOK_SECRET is not configured")
        if not signature:
            raise InvalidWebhookSignatureError("Missing Stripe-Signature header")
        try:
            event = stripe.Webhook.construct_event(payload, signature, self._webhook_secret)
        except (ValueError, stripe.SignatureVerificationError) as exc:
            raise InvalidWebhookSignatureError("Stripe webhook signature is invalid") from exc

        event_id = _field(event, "id")
        event_type = _field(event, "type")
        if event_type not in self._SUPPORTED_WEBHOOK_EVENTS:
            return None

        event_data = _field(event, "data", {})
        session = _field(event_data, "object", {})
        metadata = _field(session, "metadata") or {}
        try:
            order_id = UUID(str(_field(metadata, "order_id", "")))
        except (TypeError, ValueError):
            return None

        session_id = _field(session, "id")
        if not isinstance(event_id, str) or not isinstance(session_id, str):
            raise InvalidPaymentEventError("Stripe Checkout event is missing its event or session ID")

        raw_payment_intent = _field(session, "payment_intent")
        payment_intent_id = (
            raw_payment_intent
            if isinstance(raw_payment_intent, str)
            else _field(raw_payment_intent, "id")
        )
        raw_customer = _field(session, "customer")
        customer_id = (
            raw_customer
            if isinstance(raw_customer, str)
            else _field(raw_customer, "id")
        )

        outcome: PaymentOutcome | None = None
        if event_type == "checkout.session.completed" and _field(session, "payment_status") == "paid":
            outcome = PaymentOutcome.PAID
        elif event_type == "checkout.session.async_payment_succeeded":
            outcome = PaymentOutcome.PAID
        elif event_type == "checkout.session.async_payment_failed":
            outcome = PaymentOutcome.FAILED
        elif event_type == "checkout.session.expired":
            outcome = PaymentOutcome.CANCELED

        return CheckoutWebhookEvent(
            event_id=event_id,
            event_type=event_type,
            order_id=order_id,
            checkout_session_id=session_id,
            payment_intent_id=payment_intent_id if isinstance(payment_intent_id, str) else None,
            customer_id=customer_id if isinstance(customer_id, str) else None,
            outcome=outcome,
        )
