"""the designed HTML half of an email

Revision ID: b8e1f4c7a2d9
Revises: a3d7e9c2f150
Create Date: 2026-12-07 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b8e1f4c7a2d9'
down_revision: Union[str, Sequence[str], None] = 'a3d7e9c2f150'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('emails', sa.Column('html', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('emails', 'html')
