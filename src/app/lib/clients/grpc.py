"""Managed async gRPC channel wrapper with stub caching, error normalization, and graceful close."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, TypeVar

import structlog

from app.lib.clients.errors import (
    UpstreamResponseError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from app.lib.clients.config import GrpcEndpointConfig

__all__ = ("ManagedGrpcChannel",)

logger = structlog.get_logger(__name__)

StubT = TypeVar("StubT")


def _extract_grpc_status(exc: Exception) -> tuple[str, str] | None:
    """Return ``(status_name, details)`` when ``exc`` looks like a ``grpc.aio.AioRpcError``."""
    code_fn = getattr(exc, "code", None)
    details_fn = getattr(exc, "details", None)
    if not callable(code_fn) or not callable(details_fn):
        return None
    code = code_fn()
    code_name = getattr(code, "name", str(code))
    details = str(details_fn() or "")
    return code_name, details


class ManagedGrpcChannel:
    """Lifecycle-managed wrapper around a single named ``grpc.aio.Channel``."""

    __slots__ = ("_channel", "_closed", "_config", "_service_name", "_stubs")

    def __init__(self, service_name: str, config: GrpcEndpointConfig) -> None:
        self._service_name = service_name
        self._config = config
        self._closed = False
        self._stubs: dict[type[Any], Any] = {}
        self._channel = self._create_channel(config)

    @staticmethod
    def _create_channel(config: GrpcEndpointConfig) -> Any:
        if config.channel_factory is not None:
            return config.channel_factory(config)

        import grpc
        import grpc.aio

        options = list(config.channel_options)
        interceptors = list(config.interceptors) if config.interceptors else None
        if config.use_tls:
            credentials = grpc.ssl_channel_credentials(root_certificates=config.root_certificates)
            return grpc.aio.secure_channel(
                config.target,
                credentials,
                options=options,
                interceptors=interceptors,
            )
        return grpc.aio.insecure_channel(
            config.target,
            options=options,
            interceptors=interceptors,
        )

    @property
    def service_name(self) -> str:
        """Registered name of this upstream gRPC service."""
        return self._service_name

    @property
    def config(self) -> GrpcEndpointConfig:
        """Endpoint configuration backing this channel."""
        return self._config

    @property
    def default_timeout(self) -> float:
        """Default per-RPC deadline in seconds."""
        return self._config.default_timeout

    @property
    def is_closed(self) -> bool:
        """Whether this channel has been closed."""
        return self._closed

    @property
    def raw_channel(self) -> Any:
        """Escape hatch exposing the underlying ``grpc.aio.Channel``."""
        return self._channel

    def stub(self, stub_cls: type[StubT]) -> StubT:
        """Return a cached async gRPC Stub bound to this channel."""
        if self._closed:
            msg = f"gRPC channel for service '{self._service_name}' is closed"
            raise RuntimeError(msg)
        cached = self._stubs.get(stub_cls)
        if cached is None:
            cached = stub_cls(self._channel)
            self._stubs[stub_cls] = cached
        return cached

    def build_metadata(
        self,
        extra: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    ) -> tuple[tuple[str, str], ...]:
        """Merge configured default metadata with per-call metadata."""
        if not extra:
            return self._config.metadata
        if isinstance(extra, dict):
            extra_pairs = tuple((k.lower(), v) for k, v in extra.items())
        elif hasattr(extra, "items"):
            extra_pairs = tuple((k.lower(), v) for k, v in extra.items())  # type: ignore[union-attr]
        else:
            extra_pairs = tuple((k.lower(), v) for k, v in extra)
        return (*self._config.metadata, *extra_pairs)

    @contextmanager
    def capture_errors(self, *, method: str) -> Iterator[None]:
        """Context manager translating ``grpc.aio.AioRpcError`` into ``Upstream*Error``."""
        started = time.perf_counter()
        try:
            yield
        except Exception as exc:
            status = _extract_grpc_status(exc)
            if status is None:
                raise
            code_name, details = status
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.warning(
                "Upstream gRPC call failed",
                service=self._service_name,
                method=method,
                grpc_code=code_name,
                duration_ms=duration_ms,
            )
            if code_name == "DEADLINE_EXCEEDED":
                raise UpstreamTimeoutError(
                    self._service_name,
                    f"gRPC {method} timed out: {details or code_name}",
                ) from exc
            if code_name == "UNAVAILABLE":
                raise UpstreamUnavailableError(
                    self._service_name,
                    f"gRPC {method} unavailable: {details or code_name}",
                ) from exc
            raise UpstreamResponseError(
                self._service_name,
                f"gRPC {method} failed with {code_name}: {details}" if details else f"gRPC {method} failed with {code_name}",
                grpc_code=code_name,
                response_body=details or None,
            ) from exc
        else:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.debug(
                "Upstream gRPC call completed",
                service=self._service_name,
                method=method,
                duration_ms=duration_ms,
            )

    def connectivity_state(self, *, try_to_connect: bool = False) -> str:
        """Return the current channel connectivity state name without blocking."""
        if self._closed:
            return "CLOSED"
        get_state = getattr(self._channel, "get_state", None)
        if not callable(get_state):
            return "UNKNOWN"
        state = get_state(try_to_connect=try_to_connect)
        return str(getattr(state, "name", state))

    async def aclose(self) -> None:
        """Idempotently close the gRPC channel with the configured grace period."""
        if self._closed:
            return
        self._closed = True
        self._stubs.clear()
        close_fn = getattr(self._channel, "close", None)
        if close_fn is None:
            return
        try:
            await close_fn(grace=self._config.close_grace_seconds)
        except TypeError:
            await close_fn()
