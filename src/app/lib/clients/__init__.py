"""Managed async external HTTPX and gRPC client infrastructure."""

from __future__ import annotations

from app.lib.clients.config import (
    DEFAULT_GRPC_CHANNEL_OPTIONS,
    ClientsConfig,
    GrpcEndpointConfig,
    HttpEndpointConfig,
)
from app.lib.clients.errors import (
    UpstreamClientError,
    UpstreamConfigurationError,
    UpstreamResponseError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from app.lib.clients.grpc import ManagedGrpcChannel
from app.lib.clients.http import ManagedHttpClient
from app.lib.clients.plugin import ClientsPlugin
from app.lib.clients.registry import ClientRegistry

__all__ = (
    "DEFAULT_GRPC_CHANNEL_OPTIONS",
    "ClientRegistry",
    "ClientsConfig",
    "ClientsPlugin",
    "GrpcEndpointConfig",
    "HttpEndpointConfig",
    "ManagedGrpcChannel",
    "ManagedHttpClient",
    "UpstreamClientError",
    "UpstreamConfigurationError",
    "UpstreamResponseError",
    "UpstreamTimeoutError",
    "UpstreamUnavailableError",
)
