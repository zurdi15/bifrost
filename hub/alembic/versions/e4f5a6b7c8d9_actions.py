"""control plane: actions table, pod container states

Revision ID: e4f5a6b7c8d9
Revises: c7d2e9f1a3b4
Create Date: 2026-08-25 18:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'e4f5a6b7c8d9'
down_revision: str | None = 'c7d2e9f1a3b4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'actions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(), nullable=False),
        sa.Column('target', sa.String(), nullable=False),
        sa.Column('label', sa.String(), nullable=False, server_default=''),
        sa.Column('params_json', sa.String(), nullable=False, server_default='{}'),
        sa.Column('status', sa.String(), nullable=False, server_default='queued'),
        sa.Column('requested_ip', sa.String(), nullable=True),
        sa.Column('created_at', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.Integer(), nullable=True),
        sa.Column('finished_at', sa.Integer(), nullable=True),
        sa.Column('result_json', sa.String(), nullable=True),
        sa.Column('error', sa.String(), nullable=True),
        sa.Column('log', sa.Text(), nullable=True),
    )
    op.create_index('ix_actions_target', 'actions', ['target'])
    op.add_column('k8s_pods', sa.Column('container_states_json', sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column('k8s_pods', 'container_states_json')
    op.drop_index('ix_actions_target', table_name='actions')
    op.drop_table('actions')
