"""record what was bought and what was paid for it

Revision ID: 0039_purchase_record
Revises: 0038_site_visits
Create Date: 2026-12-30

The ledger counted credits and never money, and the pack's name arrived in
the payment metadata only to be discarded. So "who paid, and for what" could
not be answered from our own records — only guessed at, by matching a credit
count against today's price list.

Guessing would have been wrong. The packs were repriced and a plan's credit
grant changed within a week of launch, so any revenue figure derived from
current settings would misreport every earlier sale, quietly and in the
flattering direction.

Nullable, because every row already in the table predates this and no value
can be invented for them. A purchase made before today reports as unnamed
rather than as a number nobody should trust.
"""

from alembic import op
import sqlalchemy as sa

revision = "0039_purchase_record"
down_revision = "0038_site_visits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("credit_ledger", sa.Column("purchase_item", sa.String(length=40), nullable=True))
    # Minor units (kobo, cents), as the processor reported them: the integer
    # it sent, not a float we rounded.
    op.add_column("credit_ledger", sa.Column("purchase_amount", sa.Integer(), nullable=True))
    op.add_column("credit_ledger", sa.Column("purchase_currency", sa.String(length=3), nullable=True))
    # Only purchase rows carry an item, and the reports read exactly those,
    # so the index covers the rows it will actually be asked about.
    op.create_index(
        "ix_credit_ledger_purchase_item",
        "credit_ledger",
        ["purchase_item"],
        postgresql_where=sa.text("purchase_item IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_credit_ledger_purchase_item", table_name="credit_ledger")
    op.drop_column("credit_ledger", "purchase_currency")
    op.drop_column("credit_ledger", "purchase_amount")
    op.drop_column("credit_ledger", "purchase_item")
