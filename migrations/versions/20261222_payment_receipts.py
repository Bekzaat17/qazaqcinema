"""Заявки на оплату: номер и сумма фискального чека Kaspi, признак автоодобрения."""

import sqlalchemy as sa
from alembic import op

revision = "b7d2e4f1a903"
down_revision = "f26b908ad523"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_requests", sa.Column("receipt_no", sa.String(32), nullable=True))
    op.add_column("payment_requests", sa.Column("receipt_amount", sa.Integer(), nullable=True))
    op.add_column(
        "payment_requests",
        sa.Column("auto_approved", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_unique_constraint(
        "payment_requests_receipt_no_key", "payment_requests", ["receipt_no"]
    )


def downgrade() -> None:
    op.drop_constraint("payment_requests_receipt_no_key", "payment_requests", type_="unique")
    op.drop_column("payment_requests", "auto_approved")
    op.drop_column("payment_requests", "receipt_amount")
    op.drop_column("payment_requests", "receipt_no")
