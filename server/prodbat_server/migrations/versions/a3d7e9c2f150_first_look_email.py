"""when "What Prodbat found" was sent, a day after the first data

Revision ID: a3d7e9c2f150
Revises: d3a8f6c2e417
Create Date: 2026-12-07 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a3d7e9c2f150'
down_revision: Union[str, Sequence[str], None] = 'd3a8f6c2e417'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('projects', sa.Column('first_look_email_at', sa.DateTime(timezone=True), nullable=True))
    # Projects already past their first day have had their welcome: don't send it weeks late.
    op.execute("update projects set first_look_email_at = now() "
               "where first_data_at is not null and first_data_at < now() - interval '1 day'")


def downgrade() -> None:
    op.drop_column('projects', 'first_look_email_at')
