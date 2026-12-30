"""What a landing-page visitor's screen is built from.

One endpoint for the jobs they picked, one for applying to several at once.
Both read the same credit and entitlement rules as every other route: this
journey changes what somebody is shown, never what they are allowed.
"""

import uuid

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.limiter import limiter
from app.core.security import get_current_user, get_current_user_optional
from app.db.base import get_db
from app.models.job import Job
from app.models.user import User
from app.schemas.job import JobOut, job_out_for
from app.services import concierge, landing_journey, unlocking

router = APIRouter(prefix="/api/landing", tags=["landing"])


class LandingJobsOut(BaseModel):
    """The two shelves the screen draws."""

    picked: list[JobOut]
    others: list[JobOut]
    # Which slugs found nothing, so the screen can say "one of these has
    # closed" rather than quietly showing fewer jobs than were ticked.
    unknown: list[str]


class BatchApplyIn(BaseModel):
    job_ids: list[uuid.UUID] = Field(min_length=1, max_length=30)


class BatchApplyResult(BaseModel):
    job_id: uuid.UUID
    ok: bool
    # Why not, in the words the user should see. Never a code.
    reason: str | None = None


class BatchApplyOut(BaseModel):
    results: list[BatchApplyResult]
    filed: int
    credits_left: int


@router.get("/jobs", response_model=LandingJobsOut)
@limiter.limit("120/hour")
def landing_jobs(
    request: Request,
    slugs: str | None = Query(default=None, max_length=1000),
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> LandingJobsOut:
    """The picked jobs and the rest of the advertised shelf.

    Readable signed out, because the signup page shows what they picked
    before asking them to create an account. Locked exactly as the ordinary
    board is: titles and pay visible, company and link behind an unlock.
    """
    wanted = landing_journey.parse_slugs(slugs)
    picked = landing_journey.jobs_for(db, wanted)
    found = {job.slug for job in picked}

    others = landing_journey.showcase_rest(db, exclude=picked)
    unlocked = (
        unlocking.unlocked_ids(db, user, [job.id for job in picked + others])
        if user
        else set()
    )
    return LandingJobsOut(
        picked=[job_out_for(job, user, unlocked, show_title=True) for job in picked],
        others=[job_out_for(job, user, unlocked, show_title=True) for job in others],
        unknown=[s for s in wanted if s not in found],
    )


@router.post("/apply-all", response_model=BatchApplyOut)
@limiter.limit("20/hour")
def apply_to_all(
    request: Request,
    payload: BatchApplyIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BatchApplyOut:
    """Queue a concierge application for each job, one at a time.

    Deliberately not one transaction. If the credits run out at the fourth
    of six, the first three are filed and paid for and the last three are
    refused with a reason — rolling those back would take work the user
    asked for and paid for and undo it because a later job failed.

    Every job goes through the same `concierge.request` as a single apply,
    so the duplicate check, the paid-only rule, the allowance and the charge
    are the ones that already exist. Applying to six jobs cannot charge
    twice for one of them, because asking twice raises on the second.
    """
    results: list[BatchApplyResult] = []
    filed = 0
    for job_id in payload.job_ids:
        job = db.get(Job, job_id)
        if job is None:
            results.append(BatchApplyResult(job_id=job_id, ok=False, reason="That job is no longer listed."))
            continue
        try:
            concierge.request(db, user, job)
        except Exception as exc:  # the service raises user-facing messages
            results.append(BatchApplyResult(job_id=job_id, ok=False, reason=str(exc)))
        else:
            filed += 1
            results.append(BatchApplyResult(job_id=job_id, ok=True))

    db.refresh(user)
    return BatchApplyOut(results=results, filed=filed, credits_left=user.ai_credits)
