"""Drop redundant unique constraints covered by unique indexes.

Revision ID: 0003_drop_dupe_constraints
Revises: 0002_drop_cached_responses
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_drop_dupe_constraints"
down_revision: str | None = "0002_drop_cached_responses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Remove redundant constraints while preserving their unique indexes."""
    op.drop_constraint(
        "uq_idempotency_payments_payment_reference",
        "idempotency_payments",
        type_="unique",
    )
    op.drop_constraint(
        "uq_idempotency_payments_idempotency_key",
        "idempotency_payments",
        type_="unique",
    )


def downgrade() -> None:
    """Restore the named unique constraints."""
    op.create_unique_constraint(
        "uq_idempotency_payments_idempotency_key",
        "idempotency_payments",
        ["idempotency_key"],
    )
    op.create_unique_constraint(
        "uq_idempotency_payments_payment_reference",
        "idempotency_payments",
        ["payment_reference"],
    )
