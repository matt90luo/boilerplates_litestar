"""Example background queue task sharing the lifespan-managed ClientRegistry."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from litestar_queues import RetryBackoff, task

from app.domain.integrations.clients import ExternalCatalogHttpClient

if TYPE_CHECKING:
    from app.lib.clients import ClientRegistry

__all__ = ("run_sync_external_item", "sync_external_item")


async def run_sync_external_item(
    registry: ClientRegistry,
    *,
    item_id: str,
) -> dict[str, Any]:
    """Fetch an external item using the shared ``example_http`` client pool.

    Returns:
        Normalized item dictionary suitable for queue task result persistence.
    """
    http_client = await registry.get_http("example_http")
    catalog = ExternalCatalogHttpClient(http_client)
    item = await catalog.get_item(item_id)
    return item.to_dict()


@task(
    "integrations.sync_external_item",
    queue="default",
    retries=3,
    retry_backoff=RetryBackoff(initial_delay=2.0, multiplier=2.0, max_delay=30.0),
    unique_by="arguments",
)
async def sync_external_item(item_id: str) -> dict[str, Any]:
    """Background queue task reusing the application lifespan's ``ClientRegistry``.

    Works identically for in-process ASGI workers and standalone ``app queues run`` workers
    because ``WorkerConfig.run_app_lifespan`` enters the Litestar lifespan automatically.
    """
    from app import config

    return await run_sync_external_item(config.clients.get_registry(), item_id=item_id)
