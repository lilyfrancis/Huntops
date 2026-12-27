"""when an account's credits stop being usable

Revision ID: 0036_credit_validity
Revises: 0035_tier_pass
Create Date: 2026-12-27

Credits belong to a plan period, so a balance that sits untouched for a year
is a liability carried indefinitely against money taken once. Every grant
pushes this date out; when it passes, the balance is zeroed and the drop is
written to the ledger.

Deliberately left null for every existing row. Those accounts were credited
while the product said credits never expire, and nothing is taken from them
retroactively — their balance starts expiring only when they next buy.
"""

import sqlalchemy as sa
from alembic import op

revision = "0036_credit_validity"
down_revision = "0035_tier_pass"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("credits_expire_at", sa.DateTime(timezone=True), nullable=True))
    # Only rows carrying an expiry are ever swept, so the index covers those
    # alone and stays small however many accounts there are.
    op.create_index(
        "ix_users_credits_expire_at",
        "users",
        ["credits_expire_at"],
        unique=False,
        postgresql_where=sa.text("credits_expire_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_users_credits_expire_at", table_name="users")
    op.drop_column("users", "credits_expire_at")
