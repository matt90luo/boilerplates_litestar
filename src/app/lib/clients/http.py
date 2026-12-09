"""Managed async HTTPX client wrapper with logging, safe retries, and error normalization."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

import httpx
import structlog

from app.lib.clients.errors import (
    UpstreamResponseError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.lib.clients.config import HttpEndpointConfig

__all__ = ("ManagedHttpClient",)

logger = structlog.get_logger(__name__)

_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_RETRYABLE_STATUS_CODES = frozenset({502, 503, 504})
_MAX_ERROR_BODY_LEN = 512


class ManagedHttpClient:
    """Lifecycle-managed wrapper around a single named ``httpx.AsyncClient`` connection pool."""

    __slots__ = ("_client", "_closed", "_config", "_service_name")

    def __init__(self, service_name: str, config: HttpEndpointConfig) -> None:
        self._service_name = service_name
        self._config = config
        self._closed = False
        self._client = httpx.AsyncClient(
            base_url=config.base_url,
            timeout=config.build_timeout(),
            limits=config.build_limits(),
            http2=config.http2,
            headers=dict(config.headers),
            verify=config.verify,
            follow_redirects=config.follow_redirects,
            transport=config.transport,
        )

    @property
    def service_name(self) -> str:
        """Registered name of this upstream HTTP service."""
        return self._service_name

    @property
    def config(self) -> HttpEndpointConfig:
        """Endpoint configuration backing this client."""
        return self._config

    @property
    def is_closed(self) -> bool:
        """Whether the underlying ``httpx.AsyncClient`` has been closed."""
        return self._closed or self._client.is_closed

    @property
    def raw_client(self) -> httpx.AsyncClient:
        """Escape hatch exposing the underlying ``httpx.AsyncClient``."""
        return self._client

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        content: bytes | str | None = None,
        data: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        raise_for_status: bool = True,
        retry: bool | None = None,
    ) -> httpx.Response:
        """Send an async HTTP request with structured telemetry, safe retries, and error normalization.

        Retries are enabled by default only for idempotent methods (``GET``, ``HEAD``, ``OPTIONS``)
        and only on transient transport errors or HTTP 502/503/504 responses. Pass ``retry=True``
        explicitly when calling an idempotent ``POST``/``PUT`` endpoint with an idempotency key.
        """
        method_upper = method.upper()
        allow_retry = (method_upper in _IDEMPOTENT_METHODS) if retry is None else retry
        max_attempts = (self._config.max_retries + 1) if allow_retry else 1

        request_kwargs: dict[str, Any] = {}
        if params is not None:
            request_kwargs["params"] = params
        if headers is not None:
            request_kwargs["headers"] = headers
        if json is not None:
            request_kwargs["json"] = json
        if content is not None:
            request_kwargs["content"] = content
        if data is not None:
            request_kwargs["data"] = data
        if timeout is not None:
            request_kwargs["timeout"] = timeout

        for attempt in range(max_attempts):
            started = time.perf_counter()
            try:
                response = await self._client.request(method_upper, url, **request_kwargs)
            except httpx.TimeoutException as exc:
                duration_ms = round((time.perf_counter() - started) * 1000, 2)
                if attempt + 1 < max_attempts:
                    await self._backoff(attempt, method_upper, url, reason="timeout", duration_ms=duration_ms)
                    continue
                await logger.awarning(
                    "Upstream HTTP request timed out",
                    service=self._service_name,
                    method=method_upper,
                    url=url,
                    duration_ms=duration_ms,
                    attempt=attempt + 1,
                )
                raise UpstreamTimeoutError(
                    self._service_name,
                    f"HTTP {method_upper} {url} timed out",
                ) from exc
            except httpx.TransportError as exc:
                duration_ms = round((time.perf_counter() - started) * 1000, 2)
                is_retryable_transport = isinstance(
                    exc, (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError)
                )
                if is_retryable_transport and attempt + 1 < max_attempts:
                    await self._backoff(
                        attempt, method_upper, url, reason=type(exc).__name__, duration_ms=duration_ms
                    )
                    continue
                await logger.awarning(
                    "Upstream HTTP transport error",
                    service=self._service_name,
                    method=method_upper,
                    url=url,
                    duration_ms=duration_ms,
                    error_type=type(exc).__name__,
                )
                raise UpstreamUnavailableError(
                    self._service_name,
                    f"HTTP {method_upper} {url} unavailable: {type(exc).__name__}",
                ) from exc

            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            if response.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < max_attempts:
                await self._backoff(
                    attempt,
                    method_upper,
                    url,
                    reason=f"status_{response.status_code}",
                    duration_ms=duration_ms,
                )
                continue

            await logger.adebug(
                "Upstream HTTP request completed",
                service=self._service_name,
                method=method_upper,
                url=url,
                status_code=response.status_code,
                duration_ms=duration_ms,
                attempt=attempt + 1,
            )
            if raise_for_status and response.is_error:
                snippet = response.text[:_MAX_ERROR_BODY_LEN]
                raise UpstreamResponseError(
                    self._service_name,
                    f"HTTP {method_upper} {url} returned status {response.status_code}",
                    status_code=response.status_code,
                    response_body=snippet,
                )
            return response

        msg = f"Exhausted retry loop for {self._service_name} {method_upper} {url}"
        raise UpstreamUnavailableError(self._service_name, msg)

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        """Send an async HTTP GET request."""
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        """Send an async HTTP POST request."""
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        """Send an async HTTP PUT request."""
        return await self.request("PUT", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        """Send an async HTTP PATCH request."""
        return await self.request("PATCH", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        """Send an async HTTP DELETE request."""
        return await self.request("DELETE", url, **kwargs)

    async def aclose(self) -> None:
        """Idempotently close the underlying ``httpx.AsyncClient`` connection pool."""
        if self._closed:
            return
        self._closed = True
        if not self._client.is_closed:
            await self._client.aclose()

    async def _backoff(
        self,
        attempt: int,
        method: str,
        url: str,
        *,
        reason: str,
        duration_ms: float,
    ) -> None:
        delay = self._config.retry_backoff_seconds * (2**attempt)
        await logger.awarning(
            "Retrying upstream HTTP request",
            service=self._service_name,
            method=method,
            url=url,
            reason=reason,
            attempt=attempt + 1,
            backoff_seconds=delay,
            duration_ms=duration_ms,
        )
        if delay > 0:
            await asyncio.sleep(delay)
