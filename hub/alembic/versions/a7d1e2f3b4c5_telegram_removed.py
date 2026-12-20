"""telegram notifier removed: its rules go to every phone

Revision ID: a7d1e2f3b4c5
Revises: 56b163a4bf4b
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a7d1e2f3b4c5"
down_revision: str | None = "56b163a4bf4b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The phones (push) replace Telegram: a rule that sent there now reaches
    # every registered phone, so nothing it caught goes quiet.
    op.execute("UPDATE alert_rules SET notifier = 'push', target = '*' WHERE notifier = 'telegram'")
    # Deliveries still waiting for a retry have nowhere to go.
    op.execute(
        "UPDATE notification_deliveries SET status = 'skipped', "
        "last_error = 'telegram channel removed' "
        "WHERE channel = 'telegram' AND status = 'pending'"
    )


def downgrade() -> None:
    # Which push rules were Telegram ones is not kept; nothing to undo.
    pass
