"""count visits, so a signup figure has a denominator

An ad that brings a thousand people and converts five looks identical, in a
signup table, to one that brings a hundred and converts five. This is the
difference.

Nothing identifying is stored: no IP address, no user agent, no full
referrer URL. The visitor key is a random value the site generates and only
the site reads.

Indexed on visited_at and utm_source because every figure is "since when,
grouped by where from", and on visitor_key to tell visits from visitors.
This table grows with traffic rather than with signups, so it is pruned on a
schedule — see VISIT_RETENTION_DAYS.

Revision ID: 0038_site_visits
Revises: 0037_signup_attribution
"""

import sqlalchemy as sa
from alembic import op

revision = "0038_site_visits"
down_revision = "0037_signup_attribution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "site_visits",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("visited_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("visitor_key", sa.String(length=64), nullable=False),
        sa.Column("landing_path", sa.String(length=200), nullable=False),
        sa.Column("utm_source", sa.String(length=100), nullable=True),
        sa.Column("utm_medium", sa.String(length=100), nullable=True),
        sa.Column("utm_campaign", sa.String(length=100), nullable=True),
        sa.Column("utm_content", sa.String(length=100), nullable=True),
        sa.Column("referrer_host", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_site_visits_visited_at", "site_visits", ["visited_at"])
    op.create_index("ix_site_visits_visitor_key", "site_visits", ["visitor_key"])
    op.create_index("ix_site_visits_utm_source", "site_visits", ["utm_source"])


def downgrade() -> None:
    op.drop_index("ix_site_visits_utm_source", table_name="site_visits")
    op.drop_index("ix_site_visits_visitor_key", table_name="site_visits")
    op.drop_index("ix_site_visits_visited_at", table_name="site_visits")
    op.drop_table("site_visits")
