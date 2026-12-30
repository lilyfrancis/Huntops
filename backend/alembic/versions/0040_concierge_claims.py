"""claim a row to file, and record how it was filed

Two people working the queue had no way to see that the other was already
filling the same form, and nothing recorded which channel an application
actually went through — so the question of whether any of this is worth
automating had no evidence behind it.

Revision ID: 0040_concierge_claims
Revises: 0039_purchase_record
"""

import sqlalchemy as sa
from alembic import op

revision = "0040_concierge_claims"
down_revision = "0039_purchase_record"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "applications",
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "applications",
        sa.Column("filed_via", sa.String(length=20), nullable=True),
    )
    # Partial: almost every row is null and will stay null — only concierge
    # applications ever carry a channel.
    op.create_index(
        "ix_applications_filed_via",
        "applications",
        ["filed_via"],
        postgresql_where=sa.text("filed_via IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_applications_filed_via", table_name="applications")
    op.drop_column("applications", "filed_via")
    op.drop_column("applications", "claimed_at")
