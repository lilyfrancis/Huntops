"""store where somebody actually applies

Every feed hands over its own page about a job rather than the employer's
application, so the product has been sending people to a page from which
they still had to find the real application by hand. That hop is a large
part of why filing one takes forty minutes, and it is why no automation is
possible: you cannot submit to a URL you do not have.

Revision ID: 0042_apply_url
Revises: 0041_keep_the_cv_file
"""

import sqlalchemy as sa
from alembic import op

revision = "0042_apply_url"
down_revision = "0041_keep_the_cv_file"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("apply_url", sa.String(length=1000), nullable=True))
    op.add_column(
        "jobs",
        sa.Column("apply_url_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Partial, and on the checked-at rather than the link: the question the
    # resolver asks every run is "what have I not looked at yet", and most
    # rows answer null for a long time.
    op.create_index(
        "ix_jobs_apply_url_checked_at",
        "jobs",
        ["apply_url_checked_at"],
        postgresql_where=sa.text("apply_url_checked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_jobs_apply_url_checked_at", table_name="jobs")
    op.drop_column("jobs", "apply_url_checked_at")
    op.drop_column("jobs", "apply_url")
