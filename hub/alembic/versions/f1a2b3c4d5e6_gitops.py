"""control plane F10: gitops commits, argo applications, compose metadata

Revision ID: f1a2b3c4d5e6
Revises: e4f5a6b7c8d9
Create Date: 2026-08-25 21:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'f1a2b3c4d5e6'
down_revision: str | None = 'e4f5a6b7c8d9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('containers', sa.Column('compose_json', sa.String(), nullable=True))
    op.create_table(
        'gitops_commits',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('sha', sa.String(), nullable=False, unique=True),
        sa.Column('message', sa.String(), nullable=False),
        sa.Column('kind', sa.String(), nullable=False),
        sa.Column('target', sa.String(), nullable=False),
        sa.Column('files_json', sa.String(), nullable=False, server_default='[]'),
        sa.Column('action_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.Integer(), nullable=False),
        sa.Column('reverted_by', sa.String(), nullable=True),
    )
    op.create_index('ix_gitops_commits_target', 'gitops_commits', ['target'])
    op.create_table(
        'k8s_argo_apps',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'cluster_id',
            sa.Integer(),
            sa.ForeignKey('k8s_clusters.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('namespace', sa.String(), nullable=False, server_default='argocd'),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('path', sa.String(), nullable=True),
        sa.Column('repo_url', sa.String(), nullable=True),
        sa.Column('target_revision', sa.String(), nullable=True),
        sa.Column('sync_status', sa.String(), nullable=True),
        sa.Column('health_status', sa.String(), nullable=True),
        sa.Column('revision', sa.String(), nullable=True),
        sa.Column('operation_json', sa.String(), nullable=True),
        sa.Column('conditions_json', sa.String(), nullable=True),
        sa.Column('updated_at', sa.Integer(), nullable=False),
        sa.UniqueConstraint('cluster_id', 'name'),
    )


def downgrade() -> None:
    op.drop_table('k8s_argo_apps')
    op.drop_index('ix_gitops_commits_target', table_name='gitops_commits')
    op.drop_table('gitops_commits')
    op.drop_column('containers', 'compose_json')
