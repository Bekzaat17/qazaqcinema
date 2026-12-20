"""Убрать хит-парад недели в канале: журнал его публикаций больше не нужен."""

import sqlalchemy as sa
from alembic import op

revision = "a4e1c7d93b20"
down_revision = "d71c569fb803"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("music_chart_posts")


def downgrade() -> None:
    op.create_table(
        "music_chart_posts",
        sa.Column("week", sa.Date(), primary_key=True),
        sa.Column("channel_message_id", sa.BigInteger(), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
    )
