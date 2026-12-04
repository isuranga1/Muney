"""bucket currency, automatic cover, income that funds next month

Buckets get a currency (existing ones take the base currency) and an optional
bucket that covers them when they go below zero. Moves record each side in its
own bucket's currency. Income categories can fund the next month's budget.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.core.config import settings

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "budget_buckets",
        sa.Column(
            "currency",
            sa.String(length=3),
            nullable=False,
            server_default=settings.base_currency,
        ),
    )
    op.alter_column("budget_buckets", "currency", server_default=None)
    op.add_column("budget_buckets", sa.Column("cover_from_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_budget_buckets_cover_from_id_budget_buckets",
        "budget_buckets",
        "budget_buckets",
        ["cover_from_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("fund_moves", sa.Column("from_amount", sa.Numeric(18, 2), nullable=True))
    op.add_column("fund_moves", sa.Column("to_amount", sa.Numeric(18, 2), nullable=True))
    # Every bucket was in the base currency until now, so both sides are the amount.
    op.execute(
        """
        UPDATE fund_moves
        SET from_amount = CASE WHEN from_bucket_id IS NOT NULL THEN amount END,
            to_amount = CASE WHEN to_bucket_id IS NOT NULL THEN amount END
        """
    )
    op.drop_column("fund_moves", "amount")

    op.add_column(
        "categories",
        sa.Column(
            "funds_next_month", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )


def downgrade() -> None:
    op.drop_column("categories", "funds_next_month")
    op.add_column("fund_moves", sa.Column("amount", sa.Numeric(18, 2), nullable=True))
    op.execute("UPDATE fund_moves SET amount = COALESCE(to_amount, from_amount)")
    op.alter_column("fund_moves", "amount", nullable=False)
    op.drop_column("fund_moves", "to_amount")
    op.drop_column("fund_moves", "from_amount")
    op.drop_constraint(
        "fk_budget_buckets_cover_from_id_budget_buckets", "budget_buckets", type_="foreignkey"
    )
    op.drop_column("budget_buckets", "cover_from_id")
    op.drop_column("budget_buckets", "currency")
