"""k8s cluster api candidates

Revision ID: c7d2e9f1a3b4
Revises: d1e2f3a4b5c6
Create Date: 2026-08-25 10:40:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'c7d2e9f1a3b4'
down_revision: str | None = 'd1e2f3a4b5c6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'k8s_clusters',
        sa.Column('api_candidates_json', sa.String(), nullable=False, server_default='[]'),
    )


def downgrade() -> None:
    op.drop_column('k8s_clusters', 'api_candidates_json')
