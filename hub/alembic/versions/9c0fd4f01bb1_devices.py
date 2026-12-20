"""devices and Web Push (F19): devices, dismiss/test deliveries

Revision ID: 9c0fd4f01bb1
Revises: 56d19eec8480
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9c0fd4f01bb1"
down_revision: str | None = "56d19eec8480"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "token_id",
            sa.Integer(),
            sa.ForeignKey("machine_tokens.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("platform", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("app_version", sa.String(), nullable=True),
        sa.Column("push_endpoint", sa.String(), nullable=True),
        sa.Column("push_p256dh", sa.String(), nullable=True),
        sa.Column("push_auth", sa.String(), nullable=True),
        sa.Column("push_state", sa.String(), nullable=False, server_default="none"),
        sa.Column("push_updated_at", sa.Integer(), nullable=True),
    )
    # A dismiss or a test push belongs to no single notification.
    with op.batch_alter_table("notification_deliveries") as batch:
        batch.add_column(
            sa.Column("kind", sa.String(), nullable=False, server_default="notification")
        )
        batch.add_column(sa.Column("payload_json", sa.String(), nullable=True))
        batch.alter_column("notification_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM notification_deliveries WHERE notification_id IS NULL")
    with op.batch_alter_table("notification_deliveries") as batch:
        batch.alter_column("notification_id", existing_type=sa.Integer(), nullable=False)
        batch.drop_column("payload_json")
        batch.drop_column("kind")
    op.drop_table("devices")
