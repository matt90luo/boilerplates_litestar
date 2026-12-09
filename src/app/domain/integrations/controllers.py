"""Example controller demonstrating HTTPX GET/POST and gRPC calls via ClientsPlugin DI."""

from __future__ import annotations

from typing import Annotated, ClassVar

from litestar import get, post
from litestar.di import Provide
from litestar.exceptions import HTTPException
from litestar.params import Parameter
from litestar.status_codes import (
    HTTP_502_BAD_GATEWAY,
    HTTP_503_SERVICE_UNAVAILABLE,
    HTTP_504_GATEWAY_TIMEOUT,
)
from litestar_security import AuthenticationPolicy, SecureController, any_of

from app.domain.integrations.deps import provide_integrations_service
from app.domain.integrations.schemas import (
    ClientHealthSnapshot,
    ExternalItemCreate,
    ExternalItemSchema,
    RiskScoreRequest,
    RiskScoreSchema,
)
from app.domain.integrations.services import IntegrationsService
from app.lib.clients import (
    ClientRegistry,
    UpstreamClientError,
    UpstreamConfigurationError,
    UpstreamResponseError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)

__all__ = ("IntegrationsController",)


def _raise_upstream_http_exception(exc: UpstreamClientError) -> HTTPException:
    """Translate an ``UpstreamClientError`` locally into an HTTP 502/503/504 exception."""
    if isinstance(exc, UpstreamTimeoutError):
        return HTTPException(status_code=HTTP_504_GATEWAY_TIMEOUT, detail=exc.detail)
    if isinstance(exc, (UpstreamUnavailableError, UpstreamConfigurationError)):
        return HTTPException(status_code=HTTP_503_SERVICE_UNAVAILABLE, detail=exc.detail)
    if isinstance(exc, UpstreamResponseError):
        return HTTPException(status_code=HTTP_502_BAD_GATEWAY, detail=exc.detail)
    return HTTPException(status_code=HTTP_502_BAD_GATEWAY, detail=exc.detail)


class IntegrationsController(SecureController):
    """Example endpoints demonstrating async HTTP GET/POST and gRPC client usage."""

    path = "/api/integrations"
    tags = ["Integrations"]
    auth: ClassVar[AuthenticationPolicy] = any_of("session", "api-key")
    dependencies = {
        "integrations_service": Provide(provide_integrations_service, sync_to_thread=False),
    }

    @get(
        operation_id="GetExternalItem",
        path="/items/{item_id:str}",
    )
    async def get_item(
        self,
        integrations_service: IntegrationsService,
        item_id: Annotated[str, Parameter(title="External Item ID")],
    ) -> ExternalItemSchema:
        """Fetch an item from the external HTTP catalog service via GET."""
        try:
            return await integrations_service.get_item(item_id)
        except UpstreamClientError as exc:
            raise _raise_upstream_http_exception(exc) from exc

    @post(
        operation_id="CreateExternalItem",
        path="/items",
    )
    async def create_item(
        self,
        integrations_service: IntegrationsService,
        data: ExternalItemCreate,
    ) -> ExternalItemSchema:
        """Create an item in the external HTTP catalog service via POST."""
        try:
            return await integrations_service.create_item(data)
        except UpstreamClientError as exc:
            raise _raise_upstream_http_exception(exc) from exc

    @post(
        operation_id="ScoreExternalRisk",
        path="/risk-score",
    )
    async def score_risk(
        self,
        integrations_service: IntegrationsService,
        data: RiskScoreRequest,
    ) -> RiskScoreSchema:
        """Score a request using the external async gRPC risk service."""
        try:
            return await integrations_service.score_risk(data)
        except UpstreamClientError as exc:
            raise _raise_upstream_http_exception(exc) from exc

    @get(
        operation_id="ListClientHealth",
        path="/clients/health",
    )
    async def client_health(
        self,
        client_registry: ClientRegistry,
    ) -> ClientHealthSnapshot:
        """Return a non-blocking status snapshot of configured external HTTP and gRPC clients."""
        snapshot = client_registry.health_snapshot()
        return ClientHealthSnapshot(http=snapshot["http"], grpc=snapshot["grpc"])
