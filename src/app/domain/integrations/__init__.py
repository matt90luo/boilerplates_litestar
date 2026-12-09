"""Example domain demonstrating managed async HTTPX and gRPC clients."""

from __future__ import annotations

from app.domain.integrations import clients, controllers, deps, jobs, schemas, services

__all__ = (
    "clients",
    "controllers",
    "deps",
    "jobs",
    "schemas",
    "services",
)
