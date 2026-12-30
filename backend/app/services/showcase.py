"""What ad traffic is shown before anyone has signed up.

A landing page that advertises specific jobs has one failure mode that costs
real money: somebody clicks the ad, arrives, signs up, and finds the listing
dead. You have paid to acquire a person whose first experience of the product
is a broken promise.

So nothing here is written into the page. Every job on it is read from the
live table at the moment of the request, filtered to listings that are still
active, and if the role the ad pointed at has gone, the page says so and
shows what is open instead of pretending. A page built this way cannot
advertise a job that no longer exists, which is a property the marketing copy
cannot have on its own.
"""

import logging

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.enums import JobStatus
from app.models.job import Job
from app.services import markets

logger = logging.getLogger(__name__)

# How many locked roles sit under the featured one. Enough that the page
# feels like a market rather than a list; few enough to stay scannable on a
# phone, which is where nearly all Nigerian ad traffic lands.
SHOWCASE_SIZE = 9


def _open_jobs(db: Session):
    return db.query(Job).filter(Job.status == JobStatus.active)


def featured(db: Session, job_id) -> Job | None:
    """The role the advert pointed at, if it is still open."""
    if not job_id:
        return None
    job = db.get(Job, job_id)
    if not job or job.status is not JobStatus.active:
        return None
    return job


def showcase(db: Session, *, market: str | None = None, exclude_id=None) -> list[Job]:
    """Roles worth putting in front of someone who has not signed up.

    Ordered by what actually persuades: a published salary first, then
    recency. Salary is the hook, and only about one listing in ten carries
    one — so without this ordering a page of nine would show none and the
    whole section would read as vague.

    One role per company. Six listings from the same employer looks like a
    scraped feed, not a market.
    """
    query = _open_jobs(db).filter(Job.company_name.isnot(None))
    if exclude_id:
        query = query.filter(Job.id != exclude_id)
    if market:
        query = query.filter(
            (Job.market == market) | (Job.restricted_to.is_(None)) | (Job.is_remote.is_(True))
        )

    candidates = (
        query.order_by(
            # Postgres sorts nulls first on DESC; a page led by unpriced
            # listings would be the opposite of the intent.
            Job.salary_annual_max.desc().nullslast(),
            Job.created_at.desc(),
        )
        .limit(SHOWCASE_SIZE * 8)
        .all()
    )

    picked: list[Job] = []
    seen_companies: set[str] = set()
    for job in candidates:
        key = (job.company_name or "").strip().lower()
        if key in seen_companies:
            continue
        seen_companies.add(key)
        picked.append(job)
        if len(picked) >= SHOWCASE_SIZE:
            break
    return picked


def supply_counts(db: Session, *, market: str | None = None) -> dict:
    """Live figures for the page, so no number on it is typed by hand.

    A hardcoded "28,000 jobs" is wrong the day after it is written, and
    wrong in the direction that makes the page a lie.
    """
    open_jobs = _open_jobs(db)
    total = open_jobs.with_entities(func.count(Job.id)).scalar() or 0
    with_salary = (
        open_jobs.filter(Job.salary_annual_max.isnot(None))
        .with_entities(func.count(Job.id))
        .scalar()
        or 0
    )
    reachable = total
    if market:
        reachable = (
            open_jobs.filter(
                (Job.market == market)
                | (Job.restricted_to.is_(None))
                | (Job.is_remote.is_(True))
            )
            .with_entities(func.count(Job.id))
            .scalar()
            or 0
        )
    return {"open_jobs": total, "with_salary": with_salary, "you_can_apply_to": reachable}


def market_for(country: str | None) -> str | None:
    """The market a visitor's stated country maps to, if any.

    Taken from the advert's own link (?market=Nigeria), not guessed from an
    IP address: the campaign knows who it was aimed at, and a VPN does not.
    """
    if not country:
        return None
    return markets.canonical_market(country)
