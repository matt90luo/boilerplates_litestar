"""Dependency providers for the billing domain."""

from __future__ import annotations

from typing import TYPE_CHECKING

from advanced_alchemy.extensions.litestar.providers import create_service_provider

from app.domain.billing.gateway import PaymentGatewayProtocol, StripeGateway
from app.domain.billing.services import BillingService, CreditLedgerService, PaymentOrderService
from app.lib.settings import get_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

provide_payment_orders_service = create_service_provider(
    PaymentOrderService,
    error_messages={"not_found": "Payment order not found."},
)

provide_credit_ledger_service = create_service_provider(
    CreditLedgerService,
    error_messages={"not_found": "Credit ledger entry not found."},
)


def provide_stripe_gateway() -> PaymentGatewayProtocol:
    """Build a ``StripeGateway`` configured from application settings."""
    stripe_settings = get_settings().stripe
    return StripeGateway(
        secret_key=stripe_settings.SECRET_KEY,
        webhook_secret=stripe_settings.WEBHOOK_SECRET,
        pack_keys=stripe_settings.normalized_pack_keys(),
    )


def provide_billing_service(
    db_session: AsyncSession,
    stripe_gateway: PaymentGatewayProtocol,
) -> BillingService:
    """Build a request-scoped ``BillingService`` bound to the current DB session."""
    settings = get_settings()
    return BillingService(
        session=db_session,
        gateway=stripe_gateway,
        stripe_settings=settings.stripe,
        app_settings=settings.app,
    )
