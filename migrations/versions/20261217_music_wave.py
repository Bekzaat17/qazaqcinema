"""Персональные настройки и общий снимок музыкальных подборок."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "b51c2d3e4f60"
down_revision = "e9f0a1b2c3d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "music_preferences",
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.telegram_id", ondelete="CASCADE"),
                  primary_key=True, autoincrement=False),
        sa.Column("settings", JSONB(), nullable=False),
    )
    op.create_table(
        "music_digest",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("music_digest")
    op.drop_table("music_preferences")
