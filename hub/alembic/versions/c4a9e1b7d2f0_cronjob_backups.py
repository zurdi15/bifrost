"""k8s_cronjobs: which ones are backups, and what tells a late one

Revision ID: c4a9e1b7d2f0
Revises: b8e2f3a4c5d6
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c4a9e1b7d2f0"
down_revision: str | None = "b8e2f3a4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("k8s_cronjobs") as batch:
        batch.add_column(sa.Column("timezone", sa.String(), nullable=True))
        batch.add_column(
            sa.Column("backup", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(
            sa.Column("running", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("created_ts", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("last_success_ts", sa.Integer(), nullable=True))
    with op.batch_alter_table("k8s_job_runs") as batch:
        batch.add_column(sa.Column("size_bytes", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("k8s_job_runs") as batch:
        batch.drop_column("size_bytes")
    with op.batch_alter_table("k8s_cronjobs") as batch:
        for name in ("last_success_ts", "created_ts", "running", "backup", "timezone"):
            batch.drop_column(name)
