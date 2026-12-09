"""Typed configuration models for managed HTTPX and gRPC external clients."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from app.lib.clients.registry import ClientRegistry

__all__ = (
    "DEFAULT_GRPC_CHANNEL_OPTIONS",
    "ClientsConfig",
    "GrpcEndpointConfig",
    "HttpEndpointConfig",
)

DEFAULT_GRPC_CHANNEL_OPTIONS: tuple[tuple[str, Any], ...] = (
    ("grpc.keepalive_time_ms", 30_000),
    ("grpc.keepalive_timeout_ms", 10_000),
    ("grpc.keepalive_permit_without_calls", 1),
)


@dataclass(frozen=True, slots=True)
class HttpEndpointConfig:
    """Connection pool, timeout, header, and retry configuration for one named HTTP upstream."""

    base_url: str
    connect_timeout: float = 5.0
    read_timeout: float = 15.0
    write_timeout: float = 15.0
    pool_timeout: float = 5.0
    max_connections: int = 100
    max_keepalive_connections: int = 20
    keepalive_expiry: float = 30.0
    http2: bool = False
    headers: Mapping[str, str] = field(default_factory=dict)
    verify: bool | str = True
    follow_redirects: bool = False
    max_retries: int = 2
    retry_backoff_seconds: float = 0.2
    transport: httpx.AsyncBaseTransport | None = None

    @property
    def is_configured(self) -> bool:
        """Whether this HTTP endpoint has a non-empty base URL."""
        return bool(self.base_url.strip())

    def build_timeout(self) -> httpx.Timeout:
        """Build an ``httpx.Timeout`` from the configured per-phase timeouts."""
        return httpx.Timeout(
            connect=self.connect_timeout,
            read=self.read_timeout,
            write=self.write_timeout,
            pool=self.pool_timeout,
        )

    def build_limits(self) -> httpx.Limits:
        """Build ``httpx.Limits`` controlling connection pooling and keepalive."""
        return httpx.Limits(
            max_connections=self.max_connections,
            max_keepalive_connections=self.max_keepalive_connections,
            keepalive_expiry=self.keepalive_expiry,
        )


@dataclass(frozen=True, slots=True)
class GrpcEndpointConfig:
    """Channel, deadline, TLS, metadata, and graceful-close configuration for one named gRPC upstream."""

    target: str
    use_tls: bool = False
    root_certificates: bytes | None = None
    default_timeout: float = 10.0
    channel_options: tuple[tuple[str, Any], ...] = DEFAULT_GRPC_CHANNEL_OPTIONS
    metadata: tuple[tuple[str, str], ...] = ()
    close_grace_seconds: float = 5.0
    interceptors: tuple[Any, ...] = ()
    channel_factory: Callable[[GrpcEndpointConfig], Any] | None = None

    @property
    def is_configured(self) -> bool:
        """Whether this gRPC endpoint has a non-empty target address."""
        return bool(self.target.strip())


@dataclass
class ClientsConfig:
    """Top-level configuration for ``ClientsPlugin`` and ``ClientRegistry``."""

    http_endpoints: dict[str, HttpEndpointConfig] = field(default_factory=dict)
    grpc_endpoints: dict[str, GrpcEndpointConfig] = field(default_factory=dict)
    eager_connect: bool = False
    state_key: str = "client_registry"
    dependency_key: str = "client_registry"
    _active_registry: ClientRegistry | None = field(default=None, init=False, repr=False)

    def bind_registry(self, registry: ClientRegistry | None) -> None:
        """Bind or clear the active lifespan-managed ``ClientRegistry``.

        Background queue tasks running without an HTTP request can retrieve this registry
        via :meth:`get_registry`.
        """
        self._active_registry = registry

    def get_registry(self) -> ClientRegistry:
        """Return the active lifespan-managed ``ClientRegistry``.

        Raises:
            RuntimeError: If called outside an active Litestar/worker lifespan.
        """
        if self._active_registry is None:
            msg = (
                "ClientRegistry is not active. Ensure ClientsPlugin is registered and the "
                "application lifespan has started, or use 'async with ClientRegistry(config):'."
            )
            raise RuntimeError(msg)
        return self._active_registry
