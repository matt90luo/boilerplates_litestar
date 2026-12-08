"""Billing domain exceptions."""

from __future__ import annotations

from app.lib.exceptions import ApplicationClientError, ApplicationError


class BillingError(ApplicationError):
    """Base exception for billing and credit operations."""


class PaymentConfigurationError(BillingError):
    """Raised when Stripe API or catalog configuration is missing or invalid."""


class PaymentProviderError(BillingError):
    """Raised when an upstream Stripe API request fails."""


class UnknownCreditPackError(ApplicationClientError):
    """Raised when a requested credit pack lookup key is not configured."""


class IdempotencyConflictError(ApplicationClientError):
    """Raised when an idempotency key is reused with different checkout parameters."""


class InvalidWebhookSignatureError(ApplicationClientError):
    """Raised when a Stripe webhook payload fails signature verification."""


class InvalidPaymentEventError(ApplicationClientError):
    """Raised when a verified Stripe event does not match local order state."""


class InsufficientCreditsError(ApplicationClientError):
    """Raised when a user wallet does not have enough credits for consumption."""
