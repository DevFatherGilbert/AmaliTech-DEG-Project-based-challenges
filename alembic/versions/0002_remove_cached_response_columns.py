"""Remove cached response and failure columns from payment records.

Revision ID: 0002_drop_cached_responses
Revises: 0001_initial
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002_drop_cached_responses"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop persisted HTTP response details from payment operations."""
    op.drop_column("idempotency_payments", "failure_reason")
    op.drop_column("idempotency_payments", "response_body")
    op.drop_column("idempotency_payments", "response_status_code")


def downgrade() -> None:
    """Restore the nullable columns for databases rolling back this revision."""
    op.add_column(
        "idempotency_payments",
        sa.Column("response_status_code", sa.Integer(), nullable=True),
    )
    op.add_column(
        "idempotency_payments",
        sa.Column(
            "response_body",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "idempotency_payments",
        sa.Column("failure_reason", sa.Text(), nullable=True),
    )
