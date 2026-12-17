"""add source_url to api integration versions

Revision ID: 57c25f6b3639
Revises: 940e4aceb1c2
Create Date: 2026-12-16 16:20:32.944509

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '57c25f6b3639'
down_revision: str | None = '940e4aceb1c2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'api_integration_versions',
        sa.Column('source_url', sa.String(length=2000), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('api_integration_versions', 'source_url')
