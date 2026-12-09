"""Domain service orchestrating external HTTP and gRPC clients."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domain.integrations.clients import (
    ExternalCatalogClientProtocol,
    ExternalCatalogHttpClient,
    RiskScoringClientProtocol,
    RiskScoringGrpcClient,
)

if TYPE_CHECKING:
    from app.domain.integrations.schemas import (
        ExternalItemCreate,
        ExternalItemSchema,
        RiskScoreRequest,
        RiskScoreSchema,
    )
    from app.lib.clients import ClientRegistry

__all__ = ("IntegrationsService",)


class IntegrationsService:
    """Orchestrates external catalog HTTP and risk-scoring gRPC calls via protocols.

    Accepts either explicit protocol adapters (ideal for unit tests) or a ``ClientRegistry``
    that resolves each named upstream lazily only when its method is invoked.
    """

    __slots__ = ("_catalog_client", "_client_registry", "_risk_client")

    def __init__(
        self,
        *,
        catalog_client: ExternalCatalogClientProtocol | None = None,
        risk_client: RiskScoringClientProtocol | None = None,
        client_registry: ClientRegistry | None = None,
    ) -> None:
        self._catalog_client = catalog_client
        self._risk_client = risk_client
        self._client_registry = client_registry

    async def _resolve_catalog_client(self) -> ExternalCatalogClientProtocol:
        if self._catalog_client is not None:
            return self._catalog_client
        if self._client_registry is None:
            msg = "IntegrationsService requires either catalog_client or client_registry"
            raise RuntimeError(msg)
        return ExternalCatalogHttpClient(await self._client_registry.get_http("example_http"))

    async def _resolve_risk_client(self) -> RiskScoringClientProtocol:
        if self._risk_client is not None:
            return self._risk_client
        if self._client_registry is None:
            msg = "IntegrationsService requires either risk_client or client_registry"
            raise RuntimeError(msg)
        return RiskScoringGrpcClient(await self._client_registry.get_grpc("example_grpc"))

    async def get_item(self, item_id: str) -> ExternalItemSchema:
        """Retrieve an external item by ID."""
        client = await self._resolve_catalog_client()
        return await client.get_item(item_id)

    async def create_item(self, payload: ExternalItemCreate) -> ExternalItemSchema:
        """Create a new external item."""
        client = await self._resolve_catalog_client()
        return await client.create_item(payload)

    async def score_risk(self, payload: RiskScoreRequest) -> RiskScoreSchema:
        """Request an async risk score over gRPC."""
        client = await self._resolve_risk_client()
        return await client.score(payload)
