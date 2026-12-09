"""API schemas and DTOs for the integrations example domain."""

from __future__ import annotations

from app.lib.schema import CamelizedBaseStruct

__all__ = (
    "ClientHealthSnapshot",
    "ExternalItemCreate",
    "ExternalItemSchema",
    "RiskScoreRequest",
    "RiskScoreSchema",
)


class ExternalItemSchema(CamelizedBaseStruct):
    """Normalized representation of an item returned by the external HTTP catalog service."""

    id: str
    name: str
    status: str = "active"


class ExternalItemCreate(CamelizedBaseStruct):
    """Payload for creating a new item in the external HTTP catalog service."""

    name: str
    status: str = "active"


class RiskScoreRequest(CamelizedBaseStruct):
    """Input payload for scoring an action via the external gRPC risk service."""

    user_id: str
    amount_minor: int


class RiskScoreSchema(CamelizedBaseStruct):
    """Risk scoring result returned by the external gRPC risk service."""

    score: float
    decision: str


class ClientHealthSnapshot(CamelizedBaseStruct):
    """Non-blocking status snapshot of registered HTTP and gRPC clients."""

    http: dict[str, str]
    grpc: dict[str, str]
