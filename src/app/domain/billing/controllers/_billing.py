"""Authenticated user billing, checkout, order history, wallet, and ledger controller."""

from __future__ import annotations

from collections.abc import Collection
from typing import Annotated, ClassVar
from uuid import UUID

from advanced_alchemy.extensions.litestar.providers import FilterConfig, create_filter_dependencies
from advanced_alchemy.filters import FilterSet, FilterTypes
from advanced_alchemy.service.pagination import OffsetPagination
from litestar import get, post
from litestar.di import Provide
from litestar.exceptions import ClientException, HTTPException
from litestar.params import Dependency, Parameter
from litestar.status_codes import (
    HTTP_409_CONFLICT,
    HTTP_422_UNPROCESSABLE_ENTITY,
    HTTP_502_BAD_GATEWAY,
    HTTP_503_SERVICE_UNAVAILABLE,
)
from litestar_security import AuthenticationPolicy, CurrentUser, SecureController, any_of, required

from app.db import models as m
from app.domain.billing.deps import (
    provide_billing_service,
    provide_credit_ledger_service,
    provide_payment_orders_service,
    provide_stripe_gateway,
)
from app.domain.billing.errors import (
    IdempotencyConflictError,
    PaymentConfigurationError,
    PaymentProviderError,
    UnknownCreditPackError,
)
from app.domain.billing.schemas import (
    CheckoutCreate,
    CheckoutResponse,
    CreditLedgerEntrySchema,
    CreditPackSchema,
    CreditWalletSchema,
    PaymentOrderSchema,
)
from app.domain.billing.services import BillingService, CreditLedgerService, PaymentOrderService


class PaymentOrderFilterSet(FilterSet[m.PaymentOrder]):
    """Typed filter set for listing a user's payment orders."""

    model_type: ClassVar[type[m.PaymentOrder]] = m.PaymentOrder
    search_fields: ClassVar[Collection[str]] = ("pack_key", "status")
    sort_fields: ClassVar[Collection[str]] = ("created_at", "updated_at", "paid_at", "amount_minor")
    config: ClassVar[FilterConfig] = {
        "pagination_type": "limit_offset",
        "pagination_size": 20,
        "created_at": True,
        "sort_field": "created_at",
        "sort_order": "desc",
    }


class CreditLedgerFilterSet(FilterSet[m.CreditLedger]):
    """Typed filter set for listing a user's credit ledger entries."""

    model_type: ClassVar[type[m.CreditLedger]] = m.CreditLedger
    search_fields: ClassVar[Collection[str]] = ("entry_type", "description")
    sort_fields: ClassVar[Collection[str]] = ("created_at", "delta", "balance_after")
    config: ClassVar[FilterConfig] = {
        "pagination_type": "limit_offset",
        "pagination_size": 20,
        "created_at": True,
        "sort_field": "created_at",
        "sort_order": "desc",
    }


def _to_order_schema(order: m.PaymentOrder) -> PaymentOrderSchema:
    return PaymentOrderSchema(
        id=order.id,
        pack_key=order.pack_key,
        stripe_product_id=order.stripe_product_id,
        stripe_price_id=order.stripe_price_id,
        credits_amount=order.credits_amount,
        amount_minor=order.amount_minor,
        currency=order.currency,
        status=order.status,
        stripe_checkout_session_id=order.stripe_checkout_session_id,
        paid_at=order.paid_at,
        credited_at=order.credited_at,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


class BillingController(SecureController):
    """Handles personal credit packs, Stripe Checkout creation, orders, wallet, and ledger."""

    path = "/api/billing"
    tags = ["Billing"]
    auth: ClassVar[AuthenticationPolicy] = required("session")
    dependencies = {
        "stripe_gateway": Provide(provide_stripe_gateway, sync_to_thread=False),
        "billing_service": Provide(provide_billing_service, sync_to_thread=False),
        "orders_service": Provide(provide_payment_orders_service),
        "ledger_service": Provide(provide_credit_ledger_service),
    }

    @get(
        operation_id="ListCreditPacks",
        path="/packs",
        opt={"auth": any_of("session", "api-key")},
    )
    async def list_credit_packs(
        self,
        billing_service: BillingService,
        current_user: CurrentUser[m.User],
    ) -> list[CreditPackSchema]:
        """List active one-time credit packs configured in Stripe."""
        _ = current_user
        try:
            packs = await billing_service.list_credit_packs()
        except PaymentConfigurationError as exc:
            raise HTTPException(status_code=HTTP_503_SERVICE_UNAVAILABLE, detail=exc.detail) from exc
        except PaymentProviderError as exc:
            raise HTTPException(status_code=HTTP_502_BAD_GATEWAY, detail=exc.detail) from exc

        return [
            CreditPackSchema(
                pack_key=pack.pack_key,
                product_id=pack.product_id,
                name=pack.name,
                description=pack.description,
                price_id=pack.price_id,
                credits_amount=pack.credits_amount,
                amount_minor=pack.amount_minor,
                currency=pack.currency,
            )
            for pack in packs
        ]

    @post(
        operation_id="CreateCreditCheckout",
        path="/checkout",
    )
    async def create_checkout(
        self,
        billing_service: BillingService,
        current_user: CurrentUser[m.User],
        data: CheckoutCreate,
        idempotency_key: Annotated[
            str,
            Parameter(
                header="Idempotency-Key",
                min_length=1,
                max_length=255,
                description="Client-generated idempotency key for deduplicating checkout creation.",
            ),
        ],
    ) -> CheckoutResponse:
        """Create an idempotent one-time Stripe Checkout session for purchasing credits."""
        try:
            order, checkout_url = await billing_service.create_checkout(
                user=current_user,
                idempotency_key=idempotency_key,
                pack_key=data.pack_key,
            )
        except UnknownCreditPackError as exc:
            raise ClientException(status_code=HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail) from exc
        except IdempotencyConflictError as exc:
            raise ClientException(status_code=HTTP_409_CONFLICT, detail=exc.detail) from exc
        except PaymentConfigurationError as exc:
            raise HTTPException(status_code=HTTP_503_SERVICE_UNAVAILABLE, detail=exc.detail) from exc
        except PaymentProviderError as exc:
            raise HTTPException(status_code=HTTP_502_BAD_GATEWAY, detail=exc.detail) from exc

        return CheckoutResponse(order=_to_order_schema(order), checkout_url=checkout_url)

    @get(
        operation_id="ListPaymentOrders",
        path="/orders",
        opt={"auth": any_of("session", "api-key")},
        dependencies=create_filter_dependencies(PaymentOrderFilterSet),
    )
    async def list_orders(
        self,
        orders_service: PaymentOrderService,
        current_user: CurrentUser[m.User],
        filters: Annotated[list[FilterTypes], Dependency(skip_validation=True)],
    ) -> OffsetPagination[PaymentOrderSchema]:
        """List paginated payment orders belonging to the authenticated user."""
        orders, total = await orders_service.list_and_count(*filters, user_id=current_user.id)
        return orders_service.to_schema(orders, total, filters, schema_type=PaymentOrderSchema)

    @get(
        operation_id="GetPaymentOrder",
        path="/orders/{order_id:uuid}",
        opt={"auth": any_of("session", "api-key")},
    )
    async def get_order(
        self,
        billing_service: BillingService,
        current_user: CurrentUser[m.User],
        order_id: Annotated[UUID, Parameter(title="Order ID", description="Payment order identifier.")],
    ) -> PaymentOrderSchema:
        """Retrieve a single payment order owned by the authenticated user."""
        order = await billing_service.get_user_order(user_id=current_user.id, order_id=order_id)
        return _to_order_schema(order)

    @get(
        operation_id="GetCreditWallet",
        path="/wallet",
        opt={"auth": any_of("session", "api-key")},
    )
    async def get_wallet(
        self,
        billing_service: BillingService,
        current_user: CurrentUser[m.User],
    ) -> CreditWalletSchema:
        """Retrieve the authenticated user's personal credit balance."""
        wallet = await billing_service.get_or_create_wallet(current_user.id)
        return CreditWalletSchema(
            user_id=wallet.user_id,
            balance=wallet.balance,
            updated_at=wallet.updated_at,
        )

    @get(
        operation_id="ListCreditLedger",
        path="/ledger",
        opt={"auth": any_of("session", "api-key")},
        dependencies=create_filter_dependencies(CreditLedgerFilterSet),
    )
    async def list_ledger(
        self,
        ledger_service: CreditLedgerService,
        current_user: CurrentUser[m.User],
        filters: Annotated[list[FilterTypes], Dependency(skip_validation=True)],
    ) -> OffsetPagination[CreditLedgerEntrySchema]:
        """List paginated immutable credit ledger entries belonging to the authenticated user."""
        entries, total = await ledger_service.list_and_count(*filters, user_id=current_user.id)
        return ledger_service.to_schema(entries, total, filters, schema_type=CreditLedgerEntrySchema)
