"""add billing credit models

Revision ID: 9f3c2a1b8e4d
Revises: 68190fe7fac5
Create Date: 2026-12-08 10:25:00.000000

"""

import warnings
from typing import TYPE_CHECKING

import sqlalchemy as sa
from advanced_alchemy.types import GUID, ORA_JSONB, DateTimeUTC, JsonB
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ("downgrade", "upgrade", "schema_upgrades", "schema_downgrades", "data_upgrades", "data_downgrades")

sa.GUID = GUID
sa.DateTimeUTC = DateTimeUTC
sa.JsonB = JsonB
sa.ORA_JSONB = ORA_JSONB

# revision identifiers, used by Alembic.
revision = "9f3c2a1b8e4d"
down_revision = "68190fe7fac5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning)
        with op.get_context().autocommit_block():
            schema_upgrades()
            data_upgrades()


def downgrade() -> None:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning)
        with op.get_context().autocommit_block():
            data_downgrades()
            schema_downgrades()


def schema_upgrades() -> None:
    """schema upgrade migrations go here."""
    op.create_table(
        "credit_wallet",
        sa.Column("id", sa.GUID(length=16), nullable=False),
        sa.Column("user_id", sa.GUID(length=16), nullable=False),
        sa.Column("balance", sa.BigInteger(), nullable=False),
        sa.Column("stripe_customer_id", sa.String(length=255), nullable=True),
        sa.Column("sa_orm_sentinel", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.CheckConstraint("balance >= 0", name="ck_credit_wallet_balance_non_negative"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            name=op.f("fk_credit_wallet_user_id_user_account"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credit_wallet")),
        sa.UniqueConstraint("stripe_customer_id", name=op.f("uq_credit_wallet_stripe_customer_id")),
        comment="Per-user credit wallet balances",
    )
    with op.batch_alter_table("credit_wallet", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_credit_wallet_user_id"), ["user_id"], unique=True)

    op.create_table(
        "payment_order",
        sa.Column("id", sa.GUID(length=16), nullable=False),
        sa.Column("user_id", sa.GUID(length=16), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("pack_key", sa.String(length=64), nullable=False),
        sa.Column("stripe_product_id", sa.String(length=255), nullable=False),
        sa.Column("stripe_price_id", sa.String(length=255), nullable=False),
        sa.Column("credits_amount", sa.BigInteger(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("stripe_checkout_session_id", sa.String(length=255), nullable=True),
        sa.Column("stripe_payment_intent_id", sa.String(length=255), nullable=True),
        sa.Column("checkout_url", sa.Text(), nullable=True),
        sa.Column("paid_at", sa.DateTimeUTC(timezone=True), nullable=True),
        sa.Column("credited_at", sa.DateTimeUTC(timezone=True), nullable=True),
        sa.Column("sa_orm_sentinel", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.CheckConstraint("credits_amount > 0", name="ck_payment_order_credits_positive"),
        sa.CheckConstraint("amount_minor > 0", name="ck_payment_order_amount_positive"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            name=op.f("fk_payment_order_user_id_user_account"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_order")),
        sa.UniqueConstraint("stripe_checkout_session_id", name=op.f("uq_payment_order_stripe_checkout_session_id")),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_payment_order_user_idempotency"),
        comment="One-time Stripe Checkout orders for credit top-ups",
    )
    with op.batch_alter_table("payment_order", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_payment_order_status"), ["status"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_payment_order_stripe_payment_intent_id"),
            ["stripe_payment_intent_id"],
            unique=False,
        )
        batch_op.create_index("ix_payment_order_user_created", ["user_id", "created_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_payment_order_user_id"), ["user_id"], unique=False)

    op.create_table(
        "credit_ledger",
        sa.Column("id", sa.GUID(length=16), nullable=False),
        sa.Column("user_id", sa.GUID(length=16), nullable=False),
        sa.Column("wallet_id", sa.GUID(length=16), nullable=False),
        sa.Column("entry_type", sa.String(length=32), nullable=False),
        sa.Column("delta", sa.BigInteger(), nullable=False),
        sa.Column("balance_after", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("order_id", sa.GUID(length=16), nullable=True),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column(
            "metadata_json",
            sa.JSON()
            .with_variant(postgresql.JSONB(astext_type=sa.Text()), "cockroachdb")
            .with_variant(sa.ORA_JSONB(), "oracle")
            .with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.Column("sa_orm_sentinel", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["payment_order.id"],
            name=op.f("fk_credit_ledger_order_id_payment_order"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_account.id"],
            name=op.f("fk_credit_ledger_user_id_user_account"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["wallet_id"],
            ["credit_wallet.id"],
            name=op.f("fk_credit_ledger_wallet_id_credit_wallet"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credit_ledger")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_credit_ledger_idempotency_key")),
        comment="Immutable append-only credit balance ledger",
    )
    with op.batch_alter_table("credit_ledger", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_credit_ledger_entry_type"), ["entry_type"], unique=False)
        batch_op.create_index(batch_op.f("ix_credit_ledger_order_id"), ["order_id"], unique=False)
        batch_op.create_index("ix_credit_ledger_user_created", ["user_id", "created_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_credit_ledger_user_id"), ["user_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_credit_ledger_wallet_id"), ["wallet_id"], unique=False)

    op.create_table(
        "stripe_webhook_event",
        sa.Column("id", sa.GUID(length=16), nullable=False),
        sa.Column("event_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column("order_id", sa.GUID(length=16), nullable=True),
        sa.Column("processed_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.Column("sa_orm_sentinel", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTimeUTC(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["payment_order.id"],
            name=op.f("fk_stripe_webhook_event_order_id_payment_order"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stripe_webhook_event")),
        comment="Processed Stripe webhook events for idempotency",
    )
    with op.batch_alter_table("stripe_webhook_event", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_stripe_webhook_event_event_id"), ["event_id"], unique=True)
        batch_op.create_index(batch_op.f("ix_stripe_webhook_event_event_type"), ["event_type"], unique=False)
        batch_op.create_index(batch_op.f("ix_stripe_webhook_event_order_id"), ["order_id"], unique=False)


def schema_downgrades() -> None:
    """schema downgrade migrations go here."""
    with op.batch_alter_table("stripe_webhook_event", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_stripe_webhook_event_order_id"))
        batch_op.drop_index(batch_op.f("ix_stripe_webhook_event_event_type"))
        batch_op.drop_index(batch_op.f("ix_stripe_webhook_event_event_id"))
    op.drop_table("stripe_webhook_event")

    with op.batch_alter_table("credit_ledger", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_credit_ledger_wallet_id"))
        batch_op.drop_index(batch_op.f("ix_credit_ledger_user_id"))
        batch_op.drop_index("ix_credit_ledger_user_created")
        batch_op.drop_index(batch_op.f("ix_credit_ledger_order_id"))
        batch_op.drop_index(batch_op.f("ix_credit_ledger_entry_type"))
    op.drop_table("credit_ledger")

    with op.batch_alter_table("payment_order", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_payment_order_user_id"))
        batch_op.drop_index("ix_payment_order_user_created")
        batch_op.drop_index(batch_op.f("ix_payment_order_stripe_payment_intent_id"))
        batch_op.drop_index(batch_op.f("ix_payment_order_status"))
    op.drop_table("payment_order")

    with op.batch_alter_table("credit_wallet", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_credit_wallet_user_id"))
    op.drop_table("credit_wallet")


def data_upgrades() -> None:
    """Add any optional data upgrade migrations here!"""


def data_downgrades() -> None:
    """Add any optional data downgrade migrations here!"""
