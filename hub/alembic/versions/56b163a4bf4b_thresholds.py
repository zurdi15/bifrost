"""thresholds (F21): metric thresholds that replace the deployment bot's checks

Revision ID: 56b163a4bf4b
Revises: 9c0fd4f01bb1
Create Date: 2026-12-20
"""

import time
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.config import settings

revision: str = "56b163a4bf4b"
down_revision: str | None = "9c0fd4f01bb1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    table = op.create_table(
        "thresholds",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("metric", sa.String(), nullable=False),
        sa.Column("node", sa.String(), nullable=False, server_default="*"),
        sa.Column("subject", sa.String(), nullable=False, server_default="*"),
        sa.Column("op", sa.String(), nullable=False, server_default=">"),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("for_s", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("severity", sa.String(), nullable=False, server_default="warn"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.Integer(), nullable=False),
    )
    # What a homelab's own bot usually watched: a full disk, a sustained load.
    now = int(time.time())
    names = {"es": ("Disco casi lleno", "Carga alta")}
    disk, load = names.get(settings.notify_locale.lower()[:2], ("Disk almost full", "High load"))
    op.bulk_insert(
        table,
        [
            {
                "name": disk,
                "metric": "fs.used_pct",
                "node": "*",
                "subject": "*",
                "op": ">",
                "value": 90.0,
                "for_s": 300,
                "severity": "warn",
                "enabled": True,
                "created_at": now,
            },
            {
                "name": load,
                "metric": "load5_per_core",
                "node": "*",
                "subject": "*",
                "op": ">",
                "value": 1.0,
                "for_s": 600,
                "severity": "warn",
                "enabled": True,
                "created_at": now,
            },
        ],
    )


def downgrade() -> None:
    op.drop_table("thresholds")
