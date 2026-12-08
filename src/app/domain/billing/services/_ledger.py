"""Repository service for credit ledger entries."""

from __future__ import annotations

from advanced_alchemy.extensions.litestar import repository, service

from app.db import models as m


class CreditLedgerService(service.SQLAlchemyAsyncRepositoryService[m.CreditLedger]):
    """Read/list service for immutable credit ledger entries."""

    class Repo(repository.SQLAlchemyAsyncRepository[m.CreditLedger]):
        """CreditLedger SQLAlchemy repository."""

        model_type = m.CreditLedger

    repository_type = Repo
