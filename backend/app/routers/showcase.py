"""The public landing page's data.

Open to anybody, because the whole point is that it is read before signing
up. Every job on it goes through the same redaction as the rest of the
board: a page that leaked company names and apply links would be a way to
read the entire product without ever making an account.
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.limiter import limiter
from app.db.base import get_db
from app.schemas.job import JobOut, job_out_for
from app.schemas.showcase import ShowcaseOut
from app.services import showcase as showcase_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/showcase", tags=["showcase"])
settings = get_settings()


@router.get("", response_model=ShowcaseOut)
@limiter.limit("120/hour")
def landing(
    request: Request,
    job: uuid.UUID | None = None,
    market: str | None = Query(default=None, max_length=60),
    db: Session = Depends(get_db),
) -> ShowcaseOut:
    """What an advert's visitor sees before they have an account.

    `job` is the role the advert pointed at. If it has been taken down the
    page does not pretend otherwise — `featured_expired` says so, and the
    page can tell them plainly and show what is open instead. That is the
    difference between a disappointment and a bait-and-switch.
    """
    wanted_market = showcase_service.market_for(market)
    hero = showcase_service.featured(db, job)
    roles = showcase_service.showcase(
        db, market=wanted_market, exclude_id=hero.id if hero else None
    )

    # Nobody is signed in on this page, so nothing is unlocked. Passing an
    # empty set rather than skipping the call keeps one redaction rule for
    # the whole product instead of a second one that drifts.
    return ShowcaseOut(
        featured=job_out_for(hero, None, set(), show_title=True) if hero else None,
        featured_expired=bool(job and hero is None),
        jobs=[job_out_for(j, None, set(), show_title=True) for j in roles],
        counts=showcase_service.supply_counts(db, market=wanted_market),
        applications_per_plan=settings.PRO_TIER_CREDITS // settings.CONCIERGE_CREDIT_COST,
        free_reveals=settings.FREE_TIER_CREDITS // settings.UNLOCK_CREDIT_COST,
    )
