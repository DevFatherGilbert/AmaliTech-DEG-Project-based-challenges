"""Create idempotency_payments table.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the idempotency_payments table and indexes."""
    op.create_table(
        "idempotency_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payment_reference", sa.String(length=64), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("response_status_code", sa.Integer(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("idempotency_key", name="uq_idempotency_payments_idempotency_key"),
        sa.UniqueConstraint("payment_reference", name="uq_idempotency_payments_payment_reference"),
    )
    op.create_index(
        "ix_idempotency_payments_idempotency_key",
        "idempotency_payments",
        ["idempotency_key"],
        unique=True,
    )
    op.create_index(
        "ix_idempotency_payments_payment_reference",
        "idempotency_payments",
        ["payment_reference"],
        unique=True,
    )
    op.create_index(
        "ix_idempotency_payments_status_updated_at",
        "idempotency_payments",
        ["status", "updated_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the idempotency_payments table and indexes."""
    op.drop_index("ix_idempotency_payments_status_updated_at", table_name="idempotency_payments")
    op.drop_index("ix_idempotency_payments_payment_reference", table_name="idempotency_payments")
    op.drop_index("ix_idempotency_payments_idempotency_key", table_name="idempotency_payments")
    op.drop_table("idempotency_payments")
