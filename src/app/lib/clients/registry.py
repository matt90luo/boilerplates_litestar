"""Application-scoped registry managing named async HTTPX clients and gRPC channels."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import structlog

from app.lib.clients.errors import UpstreamConfigurationError
from app.lib.clients.grpc import ManagedGrpcChannel
from app.lib.clients.http import ManagedHttpClient

if TYPE_CHECKING:
    from types import TracebackType

    from app.lib.clients.config import ClientsConfig

__all__ = ("ClientRegistry",)

logger = structlog.get_logger(__name__)


class ClientRegistry:
    """Concurrency-safe registry for named HTTPX connection pools and gRPC async channels.

    Instances are normally managed by :class:`~app.lib.clients.plugin.ClientsPlugin` inside
    the Litestar application lifespan, or used standalone via ``async with ClientRegistry(config):``.
    """

    __slots__ = ("_closed", "_config", "_grpc_channels", "_http_clients", "_lock")

    def __init__(self, config: ClientsConfig) -> None:
        self._config = config
        self._http_clients: dict[str, ManagedHttpClient] = {}
        self._grpc_channels: dict[str, ManagedGrpcChannel] = {}
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def config(self) -> ClientsConfig:
        """Return the ``ClientsConfig`` backing this registry."""
        return self._config

    @property
    def is_closed(self) -> bool:
        """Whether this registry has been closed."""
        return self._closed

    async def startup(self) -> None:
        """Initialize the registry and optionally pre-warm all configured endpoints."""
        self._closed = False
        if not self._config.eager_connect:
            return
        for name, endpoint in self._config.http_endpoints.items():
            if endpoint.is_configured:
                await self.get_http(name)
        for name, endpoint in self._config.grpc_endpoints.items():
            if endpoint.is_configured:
                await self.get_grpc(name)

    async def get_http(self, name: str) -> ManagedHttpClient:
        """Return the named ``ManagedHttpClient``, creating it lazily on first access.

        Raises:
            RuntimeError: If the registry has already been closed.
            UpstreamConfigurationError: If ``name`` is unknown or has an empty ``base_url``.
        """
        if self._closed:
            msg = f"Cannot acquire HTTP client '{name}': ClientRegistry is closed"
            raise RuntimeError(msg)
        existing = self._http_clients.get(name)
        if existing is not None:
            return existing

        async with self._lock:
            if self._closed:
                msg = f"Cannot acquire HTTP client '{name}': ClientRegistry is closed"
                raise RuntimeError(msg)
            existing = self._http_clients.get(name)
            if existing is not None:
                return existing
            endpoint = self._config.http_endpoints.get(name)
            if endpoint is None or not endpoint.is_configured:
                raise UpstreamConfigurationError(
                    name,
                    f"HTTP client '{name}' is not configured (missing base_url)",
                )
            client = ManagedHttpClient(service_name=name, config=endpoint)
            self._http_clients[name] = client
            await logger.adebug("Initialized managed HTTP client", service=name, base_url=endpoint.base_url)
            return client

    async def get_grpc(self, name: str) -> ManagedGrpcChannel:
        """Return the named ``ManagedGrpcChannel``, creating it lazily on first access.

        Raises:
            RuntimeError: If the registry has already been closed.
            UpstreamConfigurationError: If ``name`` is unknown or has an empty ``target``.
        """
        if self._closed:
            msg = f"Cannot acquire gRPC channel '{name}': ClientRegistry is closed"
            raise RuntimeError(msg)
        existing = self._grpc_channels.get(name)
        if existing is not None:
            return existing

        async with self._lock:
            if self._closed:
                msg = f"Cannot acquire gRPC channel '{name}': ClientRegistry is closed"
                raise RuntimeError(msg)
            existing = self._grpc_channels.get(name)
            if existing is not None:
                return existing
            endpoint = self._config.grpc_endpoints.get(name)
            if endpoint is None or not endpoint.is_configured:
                raise UpstreamConfigurationError(
                    name,
                    f"gRPC client '{name}' is not configured (missing target)",
                )
            channel = ManagedGrpcChannel(service_name=name, config=endpoint)
            self._grpc_channels[name] = channel
            await logger.adebug("Initialized managed gRPC channel", service=name, target=endpoint.target)
            return channel

    def health_snapshot(self) -> dict[str, dict[str, str]]:
        """Return a non-blocking status snapshot of configured and active HTTP/gRPC endpoints."""
        http_status: dict[str, str] = {}
        for name, endpoint in self._config.http_endpoints.items():
            if not endpoint.is_configured:
                http_status[name] = "unconfigured"
            elif name in self._http_clients:
                http_status[name] = "closed" if self._http_clients[name].is_closed else "active"
            else:
                http_status[name] = "idle"

        grpc_status: dict[str, str] = {}
        for name, endpoint in self._config.grpc_endpoints.items():
            if not endpoint.is_configured:
                grpc_status[name] = "unconfigured"
            elif name in self._grpc_channels:
                grpc_status[name] = self._grpc_channels[name].connectivity_state(try_to_connect=False)
            else:
                grpc_status[name] = "idle"

        return {"http": http_status, "grpc": grpc_status}

    async def aclose(self) -> None:
        """Concurrently and fault-tolerantly close all open HTTP clients and gRPC channels."""
        async with self._lock:
            self._closed = True
            http_items = list(self._http_clients.items())
            grpc_items = list(self._grpc_channels.items())
            self._http_clients.clear()
            self._grpc_channels.clear()

        if not http_items and not grpc_items:
            return

        targets: list[tuple[str, str, ManagedHttpClient | ManagedGrpcChannel]] = [
            ("http", name, client) for name, client in http_items
        ] + [("grpc", name, channel) for name, channel in grpc_items]

        results = await asyncio.gather(
            *(resource.aclose() for _, _, resource in targets),
            return_exceptions=True,
        )
        for (kind, name, _), result in zip(targets, results, strict=True):
            if isinstance(result, BaseException):
                await logger.aerror(
                    "Failed to close managed upstream client",
                    kind=kind,
                    service=name,
                    error_type=type(result).__name__,
                    error=str(result),
                )
            else:
                await logger.adebug("Closed managed upstream client", kind=kind, service=name)

    async def __aenter__(self) -> ClientRegistry:
        await self.startup()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        _ = (exc_type, exc_val, exc_tb)
        await self.aclose()
