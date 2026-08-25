"""control plane F11: image tags, update policies, container image digests

Revision ID: a2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-08-25 23:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'a2b3c4d5e6f7'
down_revision: str | None = 'f1a2b3c4d5e6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('containers', sa.Column('image_digest', sa.String(), nullable=True))
    op.create_table(
        'image_tags',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('image', sa.String(), nullable=False),
        sa.Column('tag', sa.String(), nullable=False),
        sa.Column('digest', sa.String(), nullable=True),
        sa.Column('first_seen', sa.Integer(), nullable=False),
        sa.Column('last_seen', sa.Integer(), nullable=False),
        sa.UniqueConstraint('image', 'tag'),
    )
    op.create_index('ix_image_tags_image', 'image_tags', ['image'])
    op.create_table(
        'update_policies',
        sa.Column('subject', sa.String(), primary_key=True),
        sa.Column('track', sa.String(), nullable=False, server_default='major'),
        sa.Column('ignore_re', sa.String(), nullable=True),
        sa.Column('updated_at', sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('update_policies')
    op.drop_index('ix_image_tags_image', table_name='image_tags')
    op.drop_table('image_tags')
    op.drop_column('containers', 'image_digest')
