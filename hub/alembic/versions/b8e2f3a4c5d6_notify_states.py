"""notify_states: a state topic notifies when its subject changes status

Revision ID: b8e2f3a4c5d6
Revises: a7d1e2f3b4c5
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8e2f3a4c5d6"
down_revision: str | None = "a7d1e2f3b4c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notify_states",
        sa.Column("tag", sa.String(), primary_key=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("topic", sa.String(), nullable=False),
        sa.Column("since", sa.Integer(), nullable=False),
    )
    # Start from what the hub already knows, so a node that is down today
    # says nothing more until it comes back — and then says so.
    op.execute(
        "INSERT INTO notify_states (tag, status, topic, since) "
        "SELECT 'node:' || uuid, "
        "CASE status WHEN 'offline' THEN 'fail' WHEN 'degraded' THEN 'warn' ELSE 'ok' END, "
        "'node.status', CAST(strftime('%s', 'now') AS INTEGER) "
        "FROM nodes WHERE status IN ('online', 'offline', 'degraded')"
    )


def downgrade() -> None:
    op.drop_table("notify_states")
