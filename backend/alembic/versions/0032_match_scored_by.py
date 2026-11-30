"""record which scorer produced each match

Revision ID: 0032_scored_by
Revises: 0031_parse_status
Create Date: 2026-11-07

When the model cannot be reached, matches are now scored from term overlap
between the user's own CV and the listing, so a new signup sees a real
ranking instead of an empty page on the day they join.

This column is what makes that safe to undo. Without it, credit coming back
leaves two bad options: re-score everything, paying again for every job the
model has already read, or re-score nothing, leaving everyone who joined
during an outage on the weaker scores permanently. With it, the model picks
up exactly the rows it has never read.

Existing rows are "ai": every one of them was produced by the model, since
nothing else could write a match until now.
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0032_scored_by"
down_revision: Union[str, None] = "0031_parse_status"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.add_column(
        "job_matches",
        sa.Column("scored_by", sa.String(length=10), nullable=False, server_default="ai"),
    )
    op.create_index("ix_job_matches_scored_by", "job_matches", ["scored_by"])


def downgrade() -> None:
    op.drop_index("ix_job_matches_scored_by", table_name="job_matches")
    op.drop_column("job_matches", "scored_by")
