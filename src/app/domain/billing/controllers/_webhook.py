"""Public Stripe webhook receiver controller."""

from __future__ import annotations

from typing import Any

from litestar import Request, post
from litestar.di import Provide
from litestar.exceptions import ClientException, HTTPException
from litestar.status_codes import HTTP_200_OK, HTTP_400_BAD_REQUEST, HTTP_503_SERVICE_UNAVAILABLE
from litestar_security import PublicController

from app.domain.billing.deps import provide_billing_service, provide_stripe_gateway
from app.domain.billing.errors import (
    InvalidPaymentEventError,
    InvalidWebhookSignatureError,
    PaymentConfigurationError,
)
from app.domain.billing.schemas import WebhookAck
from app.domain.billing.services import BillingService


class StripeWebhookController(PublicController):
    """Receives and verifies signed Stripe Checkout webhooks."""

    path = "/api/webhooks"
    tags = ["Billing"]
    dependencies = {
        "stripe_gateway": Provide(provide_stripe_gateway, sync_to_thread=False),
        "billing_service": Provide(provide_billing_service, sync_to_thread=False),
    }

    @post(
        operation_id="StripeWebhook",
        path="/stripe",
        status_code=HTTP_200_OK,
        include_in_schema=False,
    )
    async def handle_stripe_webhook(
        self,
        request: Request[Any, Any, Any],
        billing_service: BillingService,
    ) -> WebhookAck:
        """Verify Stripe-Signature on the raw request body and settle matching orders."""
        payload = await request.body()
        signature = request.headers.get("stripe-signature", "")
        try:
            await billing_service.handle_webhook(payload=payload, signature=signature)
        except (InvalidWebhookSignatureError, InvalidPaymentEventError) as exc:
            raise ClientException(status_code=HTTP_400_BAD_REQUEST, detail=exc.detail) from exc
        except PaymentConfigurationError as exc:
            raise HTTPException(status_code=HTTP_503_SERVICE_UNAVAILABLE, detail=exc.detail) from exc
        return WebhookAck(received=True)
