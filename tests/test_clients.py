"""Unit and lifecycle integration tests for managed HTTPX/gRPC clients and integrations domain."""

from __future__ import annotations

import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin
from litestar import Litestar, get
from litestar.plugins import InitPluginProtocol
from litestar.testing import AsyncTestClient
from litestar_queues import QueuePlugin

from app.domain.integrations.clients import (
    ExternalCatalogHttpClient,
    RiskScoringGrpcClient,
)
from app.domain.integrations.controllers import IntegrationsController
from app.domain.integrations.jobs import run_sync_external_item
from app.domain.integrations.schemas import ExternalItemCreate, RiskScoreRequest
from app.domain.integrations.services import IntegrationsService
from app.lib.clients import (
    ClientRegistry,
    ClientsConfig,
    ClientsPlugin,
    GrpcEndpointConfig,
    HttpEndpointConfig,
    ManagedGrpcChannel,
    ManagedHttpClient,
    UpstreamConfigurationError,
    UpstreamResponseError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from app.server.asgi import create_app
from app.server.plugins import build_plugins

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from litestar.config.app import AppConfig


class _FakeGrpcStatus(Enum):
    DEADLINE_EXCEEDED = 4
    INVALID_ARGUMENT = 3
    UNAVAILABLE = 14


class _FakeAioRpcError(Exception):
    def __init__(self, status: _FakeGrpcStatus, details: str = "") -> None:
        super().__init__(details or status.name)
        self._status = status
        self._details = details

    def code(self) -> _FakeGrpcStatus:
        return self._status

    def details(self) -> str:
        return self._details


class _FakeGrpcChannel:
    """In-memory async gRPC channel recording unary calls and graceful close grace periods."""

    def __init__(self, *, response_payload: dict[str, Any] | None = None, error: Exception | None = None) -> None:
        self.response_payload = response_payload or {"score": 0.12, "decision": "allow"}
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.close_calls: list[float | None] = []
        self.closed = False

    def unary_unary(self, method: str, *, request_serializer: Any, response_deserializer: Any) -> Any:
        async def _invoke(
            request: Any,
            *,
            timeout: float | None = None,
            metadata: Sequence[tuple[str, str]] | None = None,
        ) -> Any:
            raw_request = request_serializer(request)
            self.calls.append(
                {
                    "method": method,
                    "payload": json.loads(raw_request.decode("utf-8")),
                    "timeout": timeout,
                    "metadata": tuple(metadata or ()),
                }
            )
            if self.error is not None:
                raise self.error
            return response_deserializer(json.dumps(self.response_payload).encode("utf-8"))

        return _invoke

    def get_state(self, *, try_to_connect: bool = False) -> SimpleNamespace:
        _ = try_to_connect
        return SimpleNamespace(name="SHUTDOWN" if self.closed else "READY")

    async def close(self, grace: float | None = None) -> None:
        self.close_calls.append(grace)
        self.closed = True


@dataclass
class _StubProbe:
    channel: Any


class _CloseTrackingHttpTransport(httpx.AsyncBaseTransport):
    def __init__(self, handler: Any, *, fail_on_close: bool = False) -> None:
        self._inner = httpx.MockTransport(handler)
        self._fail_on_close = fail_on_close
        self.closed = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        self.closed = True
        await self._inner.aclose()
        if self._fail_on_close:
            msg = "simulated close failure"
            raise RuntimeError(msg)


class ManagedHttpClientTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_get_and_post_merge_headers_and_decode_json(self) -> None:
        captured: list[tuple[str, str, dict[str, str], bytes]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append((request.method, str(request.url), dict(request.headers), request.content))
            if request.method == "GET":
                return httpx.Response(200, json={"id": "item-1", "name": "Widget", "status": "active"})
            return httpx.Response(201, json={"id": "item-2", "name": "Gadget", "status": "active"})

        config = HttpEndpointConfig(
            base_url="https://catalog.test",
            headers={"Authorization": "Bearer secret-token", "X-Service": "demo"},
            transport=httpx.MockTransport(_handler),
        )
        client = ManagedHttpClient("catalog", config)
        try:
            get_resp = await client.get("/v1/items/item-1", headers={"X-Request-ID": "req-1"})
            post_resp = await client.post("/v1/items", json={"name": "Gadget"})

            self.assertEqual(get_resp.status_code, 200)
            self.assertEqual(get_resp.json()["id"], "item-1")
            self.assertEqual(post_resp.status_code, 201)
            self.assertEqual(captured[0][0], "GET")
            self.assertEqual(captured[0][2]["authorization"], "Bearer secret-token")
            self.assertEqual(captured[0][2]["x-service"], "demo")
            self.assertEqual(captured[0][2]["x-request-id"], "req-1")
            self.assertEqual(captured[1][0], "POST")
            self.assertEqual(json.loads(captured[1][3].decode("utf-8")), {"name": "Gadget"})
        finally:
            await client.aclose()
            await client.aclose()  # idempotent
        self.assertTrue(client.is_closed)

    async def test_error_mapping_for_timeout_connect_and_http_status(self) -> None:
        def _timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        timeout_client = ManagedHttpClient(
            "slow",
            HttpEndpointConfig(
                base_url="https://slow.test",
                max_retries=0,
                transport=httpx.MockTransport(_timeout_handler),
            ),
        )
        with self.assertRaises(UpstreamTimeoutError) as timeout_ctx:
            await timeout_client.get("/ping")
        self.assertEqual(timeout_ctx.exception.service, "slow")
        await timeout_client.aclose()

        def _connect_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        down_client = ManagedHttpClient(
            "down",
            HttpEndpointConfig(
                base_url="https://down.test",
                max_retries=0,
                transport=httpx.MockTransport(_connect_handler),
            ),
        )
        with self.assertRaises(UpstreamUnavailableError) as down_ctx:
            await down_client.get("/ping")
        self.assertEqual(down_ctx.exception.service, "down")
        await down_client.aclose()

        status_client = ManagedHttpClient(
            "broken",
            HttpEndpointConfig(
                base_url="https://broken.test",
                max_retries=0,
                transport=httpx.MockTransport(lambda _req: httpx.Response(500, text="internal boom")),
            ),
        )
        with self.assertRaises(UpstreamResponseError) as status_ctx:
            await status_client.get("/fail")
        self.assertEqual(status_ctx.exception.status_code, 500)
        self.assertEqual(status_ctx.exception.response_body, "internal boom")
        await status_client.aclose()

    async def test_retry_semantics_for_get_vs_post(self) -> None:
        get_attempts = 0

        def _flaky_get(_request: httpx.Request) -> httpx.Response:
            nonlocal get_attempts
            get_attempts += 1
            if get_attempts < 3:
                return httpx.Response(503, text="temporary overload")
            return httpx.Response(200, json={"ok": True})

        get_client = ManagedHttpClient(
            "flaky",
            HttpEndpointConfig(
                base_url="https://flaky.test",
                max_retries=2,
                retry_backoff_seconds=0.0,
                transport=httpx.MockTransport(_flaky_get),
            ),
        )
        resp = await get_client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(get_attempts, 3)
        await get_client.aclose()

        post_attempts = 0

        def _flaky_post(_request: httpx.Request) -> httpx.Response:
            nonlocal post_attempts
            post_attempts += 1
            return httpx.Response(503, text="overload")

        post_client = ManagedHttpClient(
            "flaky-post",
            HttpEndpointConfig(
                base_url="https://flaky.test",
                max_retries=2,
                retry_backoff_seconds=0.0,
                transport=httpx.MockTransport(_flaky_post),
            ),
        )
        with self.assertRaises(UpstreamResponseError):
            await post_client.post("/submit", json={"a": 1})
        self.assertEqual(post_attempts, 1)

        with self.assertRaises(UpstreamResponseError):
            await post_client.post("/submit", json={"a": 1}, retry=True)
        self.assertEqual(post_attempts, 4)
        await post_client.aclose()


class ManagedGrpcChannelTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_stub_caching_metadata_error_mapping_and_graceful_close(self) -> None:
        fake_channel = _FakeGrpcChannel()
        config = GrpcEndpointConfig(
            target="risk.internal:50051",
            default_timeout=7.5,
            metadata=(("x-api-key", "grpc-secret"),),
            close_grace_seconds=3.5,
            channel_factory=lambda _cfg: fake_channel,
        )
        managed = ManagedGrpcChannel("risk", config)

        stub_a = managed.stub(_StubProbe)
        stub_b = managed.stub(_StubProbe)
        self.assertIs(stub_a, stub_b)
        self.assertIs(stub_a.channel, fake_channel)

        metadata = managed.build_metadata({"X-Request-ID": "trace-42"})
        self.assertEqual(metadata, (("x-api-key", "grpc-secret"), ("x-request-id", "trace-42")))
        self.assertEqual(managed.connectivity_state(), "READY")

        with self.assertRaises(UpstreamTimeoutError):
            with managed.capture_errors(method="RiskService/Score"):
                raise _FakeAioRpcError(_FakeGrpcStatus.DEADLINE_EXCEEDED, "deadline exceeded")

        with self.assertRaises(UpstreamUnavailableError):
            with managed.capture_errors(method="RiskService/Score"):
                raise _FakeAioRpcError(_FakeGrpcStatus.UNAVAILABLE, "server unavailable")

        with self.assertRaises(UpstreamResponseError) as resp_ctx:
            with managed.capture_errors(method="RiskService/Score"):
                raise _FakeAioRpcError(_FakeGrpcStatus.INVALID_ARGUMENT, "bad amount")
        self.assertEqual(resp_ctx.exception.grpc_code, "INVALID_ARGUMENT")
        self.assertEqual(resp_ctx.exception.response_body, "bad amount")

        await managed.aclose()
        await managed.aclose()  # idempotent
        self.assertTrue(managed.is_closed)
        self.assertEqual(fake_channel.close_calls, [3.5])
        self.assertEqual(managed.connectivity_state(), "CLOSED")


class ClientRegistryTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_lazy_init_creates_single_client_and_validates_config(self) -> None:
        config = ClientsConfig(
            http_endpoints={
                "svc": HttpEndpointConfig(
                    base_url="https://svc.test",
                    transport=httpx.MockTransport(lambda _req: httpx.Response(200)),
                ),
                "empty": HttpEndpointConfig(base_url=""),
            },
            grpc_endpoints={
                "empty_grpc": GrpcEndpointConfig(target=""),
            },
        )
        async with ClientRegistry(config) as registry:
            clients = await asyncio.gather(*(registry.get_http("svc") for _ in range(10)))
            self.assertEqual(len({id(client) for client in clients}), 1)

            with self.assertRaises(UpstreamConfigurationError):
                await registry.get_http("empty")
            with self.assertRaises(UpstreamConfigurationError):
                await registry.get_http("unknown")
            with self.assertRaises(UpstreamConfigurationError):
                await registry.get_grpc("empty_grpc")

    async def test_eager_connect_and_fault_isolated_aclose(self) -> None:
        http_transport_a = _CloseTrackingHttpTransport(lambda _req: httpx.Response(200), fail_on_close=True)
        http_transport_b = _CloseTrackingHttpTransport(lambda _req: httpx.Response(200))
        fake_grpc = _FakeGrpcChannel()

        config = ClientsConfig(
            http_endpoints={
                "a": HttpEndpointConfig(base_url="https://a.test", transport=http_transport_a),
                "b": HttpEndpointConfig(base_url="https://b.test", transport=http_transport_b),
                "unconfigured": HttpEndpointConfig(base_url=""),
            },
            grpc_endpoints={
                "g": GrpcEndpointConfig(
                    target="g.internal:50051",
                    close_grace_seconds=2.0,
                    channel_factory=lambda _cfg: fake_grpc,
                ),
            },
            eager_connect=True,
        )
        registry = ClientRegistry(config)
        await registry.startup()

        snapshot = registry.health_snapshot()
        self.assertEqual(snapshot["http"], {"a": "active", "b": "active", "unconfigured": "unconfigured"})
        self.assertEqual(snapshot["grpc"], {"g": "READY"})

        await registry.aclose()
        self.assertTrue(registry.is_closed)
        self.assertTrue(http_transport_a.closed)
        self.assertTrue(http_transport_b.closed)
        self.assertTrue(fake_grpc.closed)
        self.assertEqual(fake_grpc.close_calls, [2.0])


class ClientsPluginAndIntegrationsTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_plugin_di_lifespan_and_lifo_shutdown_order(self) -> None:
        events: list[str] = []
        http_transport = _CloseTrackingHttpTransport(lambda _req: httpx.Response(200, json={"ok": True}))
        fake_grpc = _FakeGrpcChannel()

        original_close = fake_grpc.close

        async def _tracked_grpc_close(grace: float | None = None) -> None:
            events.append("clients:grpc_close")
            await original_close(grace=grace)

        fake_grpc.close = _tracked_grpc_close  # type: ignore[method-assign]

        clients_config = ClientsConfig(
            http_endpoints={
                "example_http": HttpEndpointConfig(base_url="https://example.test", transport=http_transport),
            },
            grpc_endpoints={
                "example_grpc": GrpcEndpointConfig(
                    target="risk.test:50051",
                    channel_factory=lambda _cfg: fake_grpc,
                ),
            },
            eager_connect=True,
        )

        class _SpyQueuePlugin(InitPluginProtocol):
            def on_app_init(self, app_config: AppConfig) -> AppConfig:
                @asynccontextmanager
                async def _spy_lifespan(_app: Litestar) -> AsyncIterator[None]:
                    events.append("queue:enter")
                    try:
                        yield
                    finally:
                        # Clients must still be open while queue drains in LIFO order
                        self.assertFalse_flag = clients_config.get_registry().is_closed
                        events.append("queue:exit")

                app_config.lifespan.append(_spy_lifespan)
                return app_config

        @get("/probe")
        async def probe(client_registry: ClientRegistry) -> dict[str, Any]:
            http_client = await client_registry.get_http("example_http")
            resp = await http_client.get("/ping")
            return {"upstream": resp.json(), "same_registry": clients_config.get_registry() is client_registry}

        spy_plugin = _SpyQueuePlugin()
        app = Litestar(
            route_handlers=[probe],
            plugins=[ClientsPlugin(config=clients_config), spy_plugin],
        )

        async with AsyncTestClient(app=app) as test_client:
            res = await test_client.get("/probe")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), {"upstream": {"ok": True}, "same_registry": True})

        self.assertFalse(getattr(spy_plugin, "assertFalse_flag", True))
        self.assertEqual(events, ["queue:enter", "queue:exit", "clients:grpc_close"])
        self.assertTrue(http_transport.closed)
        self.assertTrue(fake_grpc.closed)
        with self.assertRaises(RuntimeError):
            clients_config.get_registry()

    def test_build_plugins_registers_clients_after_sqlalchemy_and_before_queue(self) -> None:
        plugin_stack = build_plugins()
        plugin_types = [type(plugin) for plugin in plugin_stack]
        alchemy_idx = plugin_types.index(SQLAlchemyPlugin)
        clients_idx = plugin_types.index(ClientsPlugin)
        queue_idx = plugin_types.index(QueuePlugin)
        self.assertLess(alchemy_idx, clients_idx)
        self.assertLess(clients_idx, queue_idx)

    async def test_integrations_adapters_service_job_and_controller_error_translation(self) -> None:
        def _catalog_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/items/timeout":
                raise httpx.ReadTimeout("slow", request=request)
            if request.url.path == "/v1/items/down":
                raise httpx.ConnectError("down", request=request)
            if request.url.path == "/v1/items/error":
                return httpx.Response(500, text="boom")
            if request.method == "GET":
                return httpx.Response(200, json={"id": "abc", "name": "Alpha", "status": "active"})
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(201, json={"id": "new-1", "name": body["name"], "status": body["status"]})

        created_channels: list[_FakeGrpcChannel] = []

        def _make_fake_grpc(_cfg: GrpcEndpointConfig) -> _FakeGrpcChannel:
            ch = _FakeGrpcChannel(response_payload={"score": 0.25, "decision": "review"})
            created_channels.append(ch)
            return ch

        clients_config = ClientsConfig(
            http_endpoints={
                "example_http": HttpEndpointConfig(
                    base_url="https://catalog.test",
                    max_retries=0,
                    transport=httpx.MockTransport(_catalog_handler),
                ),
            },
            grpc_endpoints={
                "example_grpc": GrpcEndpointConfig(
                    target="risk.test:50051",
                    default_timeout=4.0,
                    metadata=(("x-tenant", "acme"),),
                    channel_factory=_make_fake_grpc,
                ),
            },
        )

        # Direct adapter + service + queue job helper verification
        async with ClientRegistry(clients_config) as registry:
            http_adapter = ExternalCatalogHttpClient(await registry.get_http("example_http"))
            grpc_adapter = RiskScoringGrpcClient(await registry.get_grpc("example_grpc"))
            service = IntegrationsService(catalog_client=http_adapter, risk_client=grpc_adapter)

            fetched = await service.get_item("abc")
            self.assertEqual(fetched.id, "abc")
            self.assertEqual(fetched.name, "Alpha")

            created = await service.create_item(ExternalItemCreate(name="Beta", status="draft"))
            self.assertEqual(created.id, "new-1")
            self.assertEqual(created.name, "Beta")

            scored = await service.score_risk(RiskScoreRequest(user_id="user-1", amount_minor=5000))
            self.assertEqual(scored.score, 0.25)
            self.assertEqual(scored.decision, "review")
            self.assertEqual(created_channels[0].calls[0]["timeout"], 4.0)
            self.assertEqual(created_channels[0].calls[0]["metadata"], (("x-tenant", "acme"),))

            synced = await run_sync_external_item(registry, item_id="abc")
            self.assertEqual(synced["id"], "abc")

        # Controller HTTP endpoints + local 502/503/504 translation (without SecurityPlugin auth middleware)
        app = Litestar(
            route_handlers=[IntegrationsController],
            plugins=[ClientsPlugin(config=clients_config)],
        )
        async with AsyncTestClient(app=app) as test_client:
            ok_get = await test_client.get("/api/integrations/items/abc")
            self.assertEqual(ok_get.status_code, 200)
            self.assertEqual(ok_get.json()["id"], "abc")

            ok_post = await test_client.post("/api/integrations/items", json={"name": "Gamma", "status": "active"})
            self.assertEqual(ok_post.status_code, 201)
            self.assertEqual(ok_post.json()["name"], "Gamma")

            ok_grpc = await test_client.post(
                "/api/integrations/risk-score",
                json={"userId": "user-2", "amountMinor": 1200},
            )
            self.assertEqual(ok_grpc.status_code, 201)
            self.assertEqual(ok_grpc.json(), {"score": 0.25, "decision": "review"})

            health = await test_client.get("/api/integrations/clients/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["http"]["example_http"], "active")
            self.assertEqual(health.json()["grpc"]["example_grpc"], "READY")

            timeout_res = await test_client.get("/api/integrations/items/timeout")
            self.assertEqual(timeout_res.status_code, 504)

            down_res = await test_client.get("/api/integrations/items/down")
            self.assertEqual(down_res.status_code, 503)

            err_res = await test_client.get("/api/integrations/items/error")
            self.assertEqual(err_res.status_code, 502)

    def test_create_app_discovers_integrations_routes_and_queue_task(self) -> None:
        app = create_app()
        paths = {route.path for route in app.routes}
        self.assertIn("/api/integrations/items/{item_id:str}", paths)
        self.assertIn("/api/integrations/items", paths)
        self.assertIn("/api/integrations/risk-score", paths)
        self.assertIn("/api/integrations/clients/health", paths)


if __name__ == "__main__":
    unittest.main()
