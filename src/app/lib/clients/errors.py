"""Typed upstream client exceptions for HTTPX and gRPC integrations."""

from __future__ import annotations

from app.lib.exceptions import ApplicationError

__all__ = (
    "UpstreamClientError",
    "UpstreamConfigurationError",
    "UpstreamResponseError",
    "UpstreamTimeoutError",
    "UpstreamUnavailableError",
)


class UpstreamClientError(ApplicationError):
    """Base exception for all failures when communicating with an external service."""

    service: str

    def __init__(self, service: str, detail: str = "") -> None:
        self.service = service
        resolved_detail = detail or f"Upstream service '{service}' call failed"
        super().__init__(detail=resolved_detail)


class UpstreamConfigurationError(UpstreamClientError):
    """Raised when a requested external service endpoint is missing or unconfigured."""


class UpstreamTimeoutError(UpstreamClientError):
    """Raised when an upstream HTTP request or gRPC call exceeds its deadline."""


class UpstreamUnavailableError(UpstreamClientError):
    """Raised when an upstream HTTP or gRPC service cannot be reached."""


class UpstreamResponseError(UpstreamClientError):
    """Raised when an upstream service returns a non-success HTTP status or gRPC error code."""

    status_code: int | None
    grpc_code: str | None
    response_body: str | None

    def __init__(
        self,
        service: str,
        detail: str = "",
        *,
        status_code: int | None = None,
        grpc_code: str | None = None,
        response_body: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.grpc_code = grpc_code
        self.response_body = response_body
        super().__init__(service=service, detail=detail)
