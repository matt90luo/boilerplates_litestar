"""Domain-level async HTTP and gRPC client adapters for the integrations example domain."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import msgspec

from app.domain.integrations.schemas import (
    ExternalItemCreate,
    ExternalItemSchema,
    RiskScoreRequest,
    RiskScoreSchema,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.lib.clients import ManagedGrpcChannel, ManagedHttpClient

__all__ = (
    "DefaultRiskScoringStub",
    "ExternalCatalogClientProtocol",
    "ExternalCatalogHttpClient",
    "RiskScoringClientProtocol",
    "RiskScoringGrpcClient",
    "RiskScoringStubProtocol",
)


@runtime_checkable
class ExternalCatalogClientProtocol(Protocol):
    """Protocol for calling the external HTTP catalog service."""

    async def get_item(self, item_id: str) -> ExternalItemSchema: ...

    async def create_item(self, payload: ExternalItemCreate) -> ExternalItemSchema: ...


class ExternalCatalogHttpClient:
    """Async HTTP adapter wrapping ``ManagedHttpClient`` for catalog GET/POST operations."""

    __slots__ = ("_http",)

    def __init__(self, http: ManagedHttpClient) -> None:
        self._http = http

    async def get_item(self, item_id: str) -> ExternalItemSchema:
        """Fetch an item by ID via ``GET /v1/items/{item_id}``."""
        response = await self._http.get(f"/v1/items/{item_id}")
        return msgspec.json.decode(response.content, type=ExternalItemSchema)

    async def create_item(self, payload: ExternalItemCreate) -> ExternalItemSchema:
        """Create an item via ``POST /v1/items``."""
        response = await self._http.post(
            "/v1/items",
            content=msgspec.json.encode(payload),
            headers={"Content-Type": "application/json"},
        )
        return msgspec.json.decode(response.content, type=ExternalItemSchema)


@dataclass(frozen=True, slots=True)
class _ScoreRpcRequest:
    user_id: str
    amount_minor: int


@dataclass(frozen=True, slots=True)
class _ScoreRpcResponse:
    score: float
    decision: str


@runtime_checkable
class RiskScoringStubProtocol(Protocol):
    """Protocol matching either a generated ``pb2_grpc`` async stub or ``DefaultRiskScoringStub``."""

    async def Score(
        self,
        request: Any,
        *,
        timeout: float | None = None,
        metadata: Sequence[tuple[str, str]] | None = None,
    ) -> Any: ...


class DefaultRiskScoringStub:
    """Lightweight JSON-serialized unary gRPC stub used when no compiled ``pb2_grpc`` stub is supplied.

    In production with ``.proto`` definitions, pass your generated ``pb2_grpc.RiskServiceStub``
    directly to :class:`RiskScoringGrpcClient`.
    """

    def __init__(self, channel: Any) -> None:
        self._score = channel.unary_unary(
            "/risk.v1.RiskService/Score",
            request_serializer=lambda req: json.dumps(
                {"user_id": req.user_id, "amount_minor": req.amount_minor}
            ).encode("utf-8"),
            response_deserializer=lambda raw: _ScoreRpcResponse(**json.loads(raw.decode("utf-8"))),
        )

    async def Score(
        self,
        request: Any,
        *,
        timeout: float | None = None,
        metadata: Sequence[tuple[str, str]] | None = None,
    ) -> Any:
        return await self._score(request, timeout=timeout, metadata=metadata)


@runtime_checkable
class RiskScoringClientProtocol(Protocol):
    """Protocol for calling the external gRPC risk scoring service."""

    async def score(self, payload: RiskScoreRequest) -> RiskScoreSchema: ...


class RiskScoringGrpcClient:
    """Async gRPC adapter wrapping ``ManagedGrpcChannel`` with error normalization and metadata."""

    __slots__ = ("_channel", "_stub_cls")

    def __init__(
        self,
        channel: ManagedGrpcChannel,
        *,
        stub_cls: type[Any] = DefaultRiskScoringStub,
    ) -> None:
        self._channel = channel
        self._stub_cls = stub_cls

    async def score(self, payload: RiskScoreRequest) -> RiskScoreSchema:
        """Invoke ``RiskService/Score`` asynchronously and normalize the response DTO."""
        stub = self._channel.stub(self._stub_cls)
        request = _ScoreRpcRequest(user_id=payload.user_id, amount_minor=payload.amount_minor)
        with self._channel.capture_errors(method="RiskService/Score"):
            response = await stub.Score(
                request,
                timeout=self._channel.default_timeout,
                metadata=self._channel.build_metadata(),
            )
        return RiskScoreSchema(score=float(response.score), decision=str(response.decision))
