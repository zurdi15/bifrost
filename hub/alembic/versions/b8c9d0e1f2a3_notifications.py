"""notifications: inbox, deliveries, container image history (F16)

Revision ID: b8c9d0e1f2a3
Revises: a2b3c4d5e6f7
Create Date: 2026-12-20 12:00:00

"""

import time
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8c9d0e1f2a3"
down_revision: str | None = "a2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# docs/notifications.md N11: the hub ships with an inbox that is not empty.
SEEDED_RULES = (
    ("Bandeja: avisos", "*", "warning", 300),
    ("Bandeja: despliegues", "deploy.*", "info", 0),
    ("Bandeja: hub", "hub.upgraded", "info", 0),
)


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ts", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("topic", sa.String(), nullable=False),
        sa.Column("event_seq", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=False, server_default=""),
        sa.Column("project", sa.String(), nullable=True),
        sa.Column("host", sa.String(), nullable=True),
        sa.Column("url", sa.String(), nullable=True),
        sa.Column("tag", sa.String(), nullable=True),
        sa.Column("actions_json", sa.String(), nullable=False, server_default="[]"),
        sa.Column("data_json", sa.String(), nullable=False, server_default="{}"),
        sa.Column("producer_id", sa.Integer(), nullable=True),
        sa.Column("source_name", sa.String(), nullable=True),
        sa.Column("read_at", sa.Integer(), nullable=True),
        sa.Column("archived_at", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notifications_ts", "notifications", ["ts"])
    op.create_index("ix_notifications_tag", "notifications", ["tag"])

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("notification_id", sa.Integer(), nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=True),
        sa.Column("channel", sa.String(), nullable=False),
        sa.Column("target", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("sent_at", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rule_id"], ["alert_rules.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("notification_id", "channel", "target"),
    )
    op.create_index("ix_deliveries_due", "notification_deliveries", ["status", "next_attempt_at"])

    op.create_table(
        "container_images",
        sa.Column("node_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("image", sa.String(), nullable=False),
        sa.Column("image_digest", sa.String(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["node_id"], ["nodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("node_id", "name"),
    )

    with op.batch_alter_table("alert_rules") as batch:
        batch.add_column(sa.Column("match_json", sa.String(), nullable=True))
    with op.batch_alter_table("k8s_argo_apps") as batch:
        batch.add_column(sa.Column("resources_json", sa.String(), nullable=True))

    rules = sa.table(
        "alert_rules",
        sa.column("name", sa.String),
        sa.column("kind", sa.String),
        sa.column("min_severity", sa.String),
        sa.column("notifier", sa.String),
        sa.column("target", sa.String),
        sa.column("cooldown_s", sa.Integer),
        sa.column("enabled", sa.Boolean),
        sa.column("created_at", sa.Integer),
    )
    now = int(time.time())
    op.bulk_insert(
        rules,
        [
            {
                "name": name,
                "kind": kind,
                "min_severity": severity,
                "notifier": "inbox",
                "target": "",
                "cooldown_s": cooldown,
                "enabled": True,
                "created_at": now,
            }
            for name, kind, severity, cooldown in SEEDED_RULES
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM alert_rules WHERE notifier = 'inbox'")
    with op.batch_alter_table("k8s_argo_apps") as batch:
        batch.drop_column("resources_json")
    with op.batch_alter_table("alert_rules") as batch:
        batch.drop_column("match_json")
    op.drop_table("container_images")
    op.drop_index("ix_deliveries_due", table_name="notification_deliveries")
    op.drop_table("notification_deliveries")
    op.drop_index("ix_notifications_tag", table_name="notifications")
    op.drop_index("ix_notifications_ts", table_name="notifications")
    op.drop_table("notifications")
