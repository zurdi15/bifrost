"""producer ingest: idempotency keys on notifications (F18)

Revision ID: 56d19eec8480
Revises: aa79f1414da2
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "56d19eec8480"
down_revision: str | None = "aa79f1414da2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("notifications") as batch:
        batch.add_column(sa.Column("idempotency_key", sa.String(), nullable=True))
    op.create_index(
        "ux_notifications_idempotency",
        "notifications",
        ["producer_id", "idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_notifications_idempotency", table_name="notifications")
    with op.batch_alter_table("notifications") as batch:
        batch.drop_column("idempotency_key")
