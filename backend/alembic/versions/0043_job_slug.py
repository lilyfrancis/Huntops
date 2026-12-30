"""the name the landing page knows a job by

Set by hand, never derived from the title: the page is written before the
listing is imported, and a slug generated from a title would change when
somebody fixed a typo in it, silently detaching every ad pointing at it.

Revision ID: 0043_job_slug
Revises: 0042_apply_url
"""

import sqlalchemy as sa
from alembic import op

revision = "0043_job_slug"
down_revision = "0042_apply_url"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("slug", sa.String(length=80), nullable=True))
    # Unique, so two jobs cannot answer to one advertised name. Partial, so
    # the nulls on every other job do not collide with each other.
    op.create_index(
        "ix_jobs_slug", "jobs", ["slug"], unique=True,
        postgresql_where=sa.text("slug IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_jobs_slug", table_name="jobs")
    op.drop_column("jobs", "slug")
