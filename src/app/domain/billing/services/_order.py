"""Repository service for payment orders."""

from __future__ import annotations

from advanced_alchemy.extensions.litestar import repository, service

from app.db import models as m


class PaymentOrderService(service.SQLAlchemyAsyncRepositoryService[m.PaymentOrder]):
    """Read/list service for user payment orders."""

    class Repo(repository.SQLAlchemyAsyncRepository[m.PaymentOrder]):
        """PaymentOrder SQLAlchemy repository."""

        model_type = m.PaymentOrder

    repository_type = Repo
