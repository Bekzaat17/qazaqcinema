"""Приведи друга: кто пригласил и когда выдана награда."""

import sqlalchemy as sa
from alembic import op

revision = "c3a9e5d7b214"
down_revision = "b7d2e4f1a903"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("referred_by", sa.BigInteger(), nullable=True))
    op.add_column(
        "users", sa.Column("referral_rewarded_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_users_referred_by", "users", ["referred_by"])


def downgrade() -> None:
    op.drop_index("ix_users_referred_by", table_name="users")
    op.drop_column("users", "referral_rewarded_at")
    op.drop_column("users", "referred_by")
