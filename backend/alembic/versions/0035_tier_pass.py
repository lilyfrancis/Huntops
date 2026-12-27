"""when a one-off tier pass runs out

Revision ID: 0035_tier_pass
Revises: 0034_marketing_opt_in
Create Date: 2026-12-27

Plans can be sold as thirty-day passes rather than subscriptions, because a
subscription needs a card or a direct-debit mandate and an account whose card
channel is not live can offer only the mandate, which asks for a BVN. A pass
is a one-off charge, so it takes a bank transfer or USSD.

Null means the tier does not lapse on its own: every free account, and any
real subscription, which ends when Paystack says so.
"""

import sqlalchemy as sa
from alembic import op

revision = "0035_tier_pass"
down_revision = "0034_marketing_opt_in"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("tier_expires_at", sa.DateTime(timezone=True), nullable=True))
    # Only rows with an expiry are ever swept, so the index covers those
    # alone and stays small however many free accounts there are.
    op.create_index(
        "ix_users_tier_expires_at",
        "users",
        ["tier_expires_at"],
        unique=False,
        postgresql_where=sa.text("tier_expires_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_users_tier_expires_at", table_name="users")
    op.drop_column("users", "tier_expires_at")
