"""The jobs a landing-page visitor arrived for.

Someone clicks a role in an advert, ticks a few more on the page, and lands
on signup. Everything they picked travels as slugs in the URL, and this is
what turns those back into jobs.

Kept apart from the ordinary feed on purpose. This journey exists for
people who arrived from one advertised page and have not told us anything
about themselves yet — no preferences, no CV, often no idea what the
product is. A visitor who came any other way must see exactly what they saw
before, so none of this reaches them.
"""

import logging

from sqlalchemy.orm import Session

from app.models.enums import JobStatus
from app.models.job import Job

logger = logging.getLogger(__name__)

# What one URL may carry. Someone who ticks every job on the page is near
# this; anything far above it is a crafted URL, not a person.
MOST_SLUGS = 30


def parse_slugs(raw: str | None) -> list[str]:
    """The slugs in a `jobs=` parameter, in the order they were ticked.

    Order is kept because the page puts the job the advert was about first,
    and that is the one the visitor came for.
    """
    if not raw:
        return []
    seen: list[str] = []
    for part in raw.split(","):
        slug = part.strip().lower()[:80]
        if slug and slug not in seen:
            seen.append(slug)
        if len(seen) >= MOST_SLUGS:
            break
    return seen


def jobs_for(db: Session, slugs: list[str]) -> list[Job]:
    """The live jobs behind those slugs, in the order asked for.

    A slug that matches nothing is skipped rather than reported: an advert
    outlives the listing it points at, and a visitor arriving the week after
    a role closed should see the others, not an error about a job they never
    chose to care about.
    """
    if not slugs:
        return []
    found = {
        job.slug: job
        for job in db.query(Job)
        .filter(Job.slug.in_(slugs), Job.status == JobStatus.active)
        .all()
        if job.slug
    }
    missing = [s for s in slugs if s not in found]
    if missing:
        logger.info("Landing page asked for unknown or closed slugs: %s", ", ".join(missing))
    return [found[s] for s in slugs if s in found]


def showcase_rest(db: Session, *, exclude: list[Job], limit: int = 12) -> list[Job]:
    """The other advertised jobs, for the rest of the screen.

    Only jobs carrying a slug: this is the landing page's own shelf, not the
    general feed. Showing the general feed here would be showing somebody
    their matches before they have told us anything to match on.
    """
    taken = {job.id for job in exclude}
    rows = (
        db.query(Job)
        .filter(Job.slug.isnot(None), Job.status == JobStatus.active)
        .order_by(Job.salary_annual_max.desc().nullslast(), Job.created_at.desc())
        .limit(limit + len(taken))
        .all()
    )
    return [job for job in rows if job.id not in taken][:limit]
