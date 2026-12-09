"""Litestar InitPluginProtocol integration for managed HTTPX and gRPC clients."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from litestar.di import Provide
from litestar.plugins import InitPluginProtocol

from app.lib.clients.grpc import ManagedGrpcChannel
from app.lib.clients.http import ManagedHttpClient
from app.lib.clients.registry import ClientRegistry

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from litestar import Litestar
    from litestar.config.app import AppConfig
    from litestar.datastructures import State

    from app.lib.clients.config import ClientsConfig

__all__ = ("ClientsPlugin",)


class ClientsPlugin(InitPluginProtocol):
    """Litestar plugin managing external HTTPX and gRPC client lifecycles and DI."""

    __slots__ = ("_config",)

    def __init__(self, config: ClientsConfig) -> None:
        self._config = config

    @property
    def config(self) -> ClientsConfig:
        """Return the ``ClientsConfig`` bound to this plugin."""
        return self._config

    def on_app_init(self, app_config: AppConfig) -> AppConfig:
        """Register lifespan hooks, DI provider, and signature namespace entries."""
        app_config.lifespan.append(self._lifespan)
        app_config.dependencies[self._config.dependency_key] = Provide(
            self._provide_registry,
            sync_to_thread=False,
        )
        app_config.signature_namespace.update(
            {
                "ClientRegistry": ClientRegistry,
                "ManagedHttpClient": ManagedHttpClient,
                "ManagedGrpcChannel": ManagedGrpcChannel,
            }
        )
        return app_config

    @asynccontextmanager
    async def _lifespan(self, app: Litestar) -> AsyncIterator[None]:
        registry = ClientRegistry(self._config)
        await registry.startup()
        setattr(app.state, self._config.state_key, registry)
        self._config.bind_registry(registry)
        try:
            yield
        finally:
            self._config.bind_registry(None)
            try:
                await registry.aclose()
            finally:
                if hasattr(app.state, self._config.state_key):
                    delattr(app.state, self._config.state_key)

    def _provide_registry(self, state: State) -> ClientRegistry:
        return getattr(state, self._config.state_key)
