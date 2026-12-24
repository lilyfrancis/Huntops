"""re-infer job families with the broadened patterns

Revision ID: 0033_reinfer_lanes
Revises: 0032_scored_by
Create Date: 2026-12-24

Measured on real Lagos listings: sixteen of thirty-eight landed in `other`,
including "Head of Sales", "Senior Sales Manager" and "Director of
Operations". `other` is excluded the moment a user picks any job family, so
a third of the Nigerian supply was invisible to exactly the people it was
for — and from the feed that looks like there being no jobs, which is how it
was reported.

The patterns named a handful of US-style titles and missed the ordinary
ones. Broadening them only helps jobs ingested afterwards, so every row
already stored keeps its wrong lane unless this runs. It goes in a
migration for the same reason 0030 does: a data fix that a deploy does not
apply is a data fix that does not happen.

Only rows whose lane actually changes are written, so re-running costs
nothing. Nothing is fetched and no model is called — the title and
description are already on the row.
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0033_reinfer_lanes"
down_revision: Union[str, None] = "0032_scored_by"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

CHUNK = 1000


def upgrade() -> None:
    try:
        from app.services.aggregation import infer_lane
    except Exception as e:  # pragma: no cover - only if the package moves
        print(f"\n  SKIPPED lane re-inference: {e}\n")
        return

    bind = op.get_bind()
    total = bind.execute(sa.text("SELECT COUNT(*) FROM jobs")).scalar() or 0
    changed = 0
    rescued = 0
    offset = 0

    while offset < total:
        rows = bind.execute(
            sa.text("SELECT id, title, description, lane FROM jobs ORDER BY id LIMIT :l OFFSET :o"),
            {"l": CHUNK, "o": offset},
        ).mappings().all()
        offset += CHUNK

        updates = []
        for row in rows:
            lane = infer_lane(row["title"] or "", row["description"] or "")
            if lane.value == (row["lane"] or ""):
                continue
            if (row["lane"] or "") == "other":
                rescued += 1
            changed += 1
            updates.append({"id": row["id"], "lane": lane.value})

        if updates:
            bind.execute(sa.text("UPDATE jobs SET lane = :lane WHERE id = :id"), updates)

    # `rescued` is the number that matters: each was a job no user with a
    # job family selected could see.
    print(f"  Job families re-inferred: {changed} of {total} changed, {rescued} rescued from 'other'.")


def downgrade() -> None:
    """Nothing to undo: the previous values were wrong rather than different,
    and were not recorded anywhere to restore from."""
