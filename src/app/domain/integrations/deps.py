"""Litestar dependency providers for the integrations example domain."""

from __future__ import annotations

from app.domain.integrations.clients import (
    ExternalCatalogClientProtocol,
    ExternalCatalogHttpClient,
    RiskScoringClientProtocol,
    RiskScoringGrpcClient,
)
from app.domain.integrations.services import IntegrationsService
from app.lib.clients import ClientRegistry

__all__ = (
    "provide_external_catalog_client",
    "provide_integrations_service",
    "provide_risk_scoring_client",
)


async def provide_external_catalog_client(
    client_registry: ClientRegistry,
) -> ExternalCatalogClientProtocol:
    """Build a lightweight HTTP adapter backed by the shared ``example_http`` pool."""
    http_client = await client_registry.get_http("example_http")
    return ExternalCatalogHttpClient(http_client)


async def provide_risk_scoring_client(
    client_registry: ClientRegistry,
) -> RiskScoringClientProtocol:
    """Build a lightweight gRPC adapter backed by the shared ``example_grpc`` channel."""
    grpc_channel = await client_registry.get_grpc("example_grpc")
    return RiskScoringGrpcClient(grpc_channel)


def provide_integrations_service(
    client_registry: ClientRegistry,
) -> IntegrationsService:
    """Build an ``IntegrationsService`` backed by the lifespan-managed ``ClientRegistry``."""
    return IntegrationsService(client_registry=client_registry)
