"""Длинное описание фильма для страницы сайта."""

import sqlalchemy as sa
from alembic import op

revision = "d5f1b8c27e36"
down_revision = "c3a9e5d7b214"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("movies", sa.Column("long_description", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("movies", "long_description")
