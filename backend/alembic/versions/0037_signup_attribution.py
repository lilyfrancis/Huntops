"""where each account came from, and which ones are ours

Four columns from the landing URL's query string, written once at
registration, plus a flag for the accounts made while testing.

Existing rows are left null, which the reports read as "direct / none".
That is the truth about them: nobody recorded where they came from, and
guessing a source would put invented numbers next to real ad spend.

The flag is false for everyone to begin with, including the owner's own
test accounts, because the database cannot know which those are. They get
marked from the admin Users page.

Revision ID: 0037_signup_attribution
Revises: 0036_credit_validity
"""

import sqlalchemy as sa
from alembic import op

revision = "0037_signup_attribution"
down_revision = "0036_credit_validity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("utm_source", sa.String(length=100), nullable=True))
    op.add_column("users", sa.Column("utm_medium", sa.String(length=100), nullable=True))
    op.add_column("users", sa.Column("utm_campaign", sa.String(length=100), nullable=True))
    op.add_column("users", sa.Column("utm_content", sa.String(length=100), nullable=True))
    # Not null with a server default: the reports count rows where this is
    # false, and a null would be neither counted nor excluded.
    op.add_column(
        "users",
        sa.Column("is_test", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Every report groups by source, and this table grows with signups.
    op.create_index("ix_users_utm_source", "users", ["utm_source"])


def downgrade() -> None:
    op.drop_index("ix_users_utm_source", table_name="users")
    op.drop_column("users", "is_test")
    op.drop_column("users", "utm_content")
    op.drop_column("users", "utm_campaign")
    op.drop_column("users", "utm_medium")
    op.drop_column("users", "utm_source")
