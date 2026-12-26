"""record consent to marketing email

Revision ID: 0034_marketing_opt_in
Revises: 0033_reinfer_lanes
Create Date: 2026-12-26

The signup form asked for a name, an email and a password, so there was no
record of anybody agreeing to be emailed anything beyond the product itself.
A nurture sequence sent on that basis has no consent behind it, which under
the NDPR and the GDPR makes the list unusable rather than merely impolite.

Default false, and the box at signup is unticked, because a pre-ticked box
is not consent under either. The timestamp is stored alongside because the
question a complaint asks is "when did they agree", and `true` is not an
answer to it.

Everyone who signed up before this did so without being asked, so they are
false — which is correct, not a gap to backfill.
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0034_marketing_opt_in"
down_revision: Union[str, None] = "0033_reinfer_lanes"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("marketing_opt_in", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "users",
        sa.Column("marketing_opt_in_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "marketing_opt_in_at")
    op.drop_column("users", "marketing_opt_in")
