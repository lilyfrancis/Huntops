import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import desc, nulls_last, or_
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.limiter import limiter
from app.core.security import get_current_user_optional, get_current_user, require_employer, require_job_seeker
from app.db.base import get_db
from app.models.application import Application
from app.models.enums import JobStatus, OutreachStatus, UserRole
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.outreach import Outreach
from app.models.user import User
from app.schemas.job import FeedItemOut, JobCreate, JobOut, JobUpdate, job_out_for
from app.services import preferences, unlocking
from app.services.ghost_detection import GHOST_THRESHOLD
from app.services.salary_parsing import parse_salary

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
settings = get_settings()


@router.post("", response_model=JobOut, status_code=201)
def create_job(
    payload: JobCreate,
    current_user: User = Depends(require_employer),
    db: Session = Depends(get_db),
) -> Job:
    if not current_user.is_approved:
        raise HTTPException(status_code=403, detail="Your employer account is pending approval")

    parsed_salary = parse_salary(payload.salary_range)
    job = Job(
        **payload.model_dump(),
        salary_annual_min=parsed_salary["annual_min"] if parsed_salary else None,
        salary_annual_max=parsed_salary["annual_max"] if parsed_salary else None,
        salary_currency=parsed_salary["currency"] if parsed_salary else None,
        employer_id=current_user.id,
        employer_name=current_user.full_name,
        company_name=current_user.company_name,
        status=JobStatus.active if settings.AUTO_APPROVE_JOBS else JobStatus.pending,
        source="internal",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


@router.get("", response_model=list[JobOut])
@limiter.limit("240/hour")
def list_jobs(
    request: Request,
    location: str | None = None,
    job_type: str | None = None,
    featured_only: bool = False,
    hide_ghosts: bool = False,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    current_user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> list[JobOut]:
    """Redacted for the same viewers as the feed and the detail route.

    This took no viewer at all and returned the rows as they came out of the
    database, so a hundred unredacted listings — company, source and apply
    URL — were a single unauthenticated request away, and the paywall the
    rest of the product enforces was decorative. The detail route had the
    same hole and was fixed; this one is the same fix, and matters more,
    because it leaks in bulk rather than one job at a time.

    Rate limited because the cheapest way to take the whole board is still
    to page through this endpoint, redacted or not, and a limit is what
    makes that cost something.
    """
    query = db.query(Job).filter(Job.status == JobStatus.active)

    if location:
        query = query.filter(Job.location.ilike(f"%{location}%"))
    if job_type:
        query = query.filter(Job.job_type == job_type)
    if featured_only:
        query = query.filter(Job.is_featured.is_(True))
    if hide_ghosts:
        # Unscanned jobs stay visible — absence of a score isn't evidence of a ghost.
        query = query.filter((Job.ghost_score.is_(None)) | (Job.ghost_score < GHOST_THRESHOLD))

    query = query.order_by(desc(Job.is_featured), desc(Job.created_at))
    jobs = query.offset(skip).limit(limit).all()

    # One query for the unlocks rather than one per job: this is a list
    # endpoint, and the redaction has to be cheap enough that nobody is
    # ever tempted to skip it for speed.
    unlocked = unlocking.unlocked_ids(db, current_user, [job.id for job in jobs])
    return [job_out_for(job, current_user, unlocked) for job in jobs]


@router.get("/feed", response_model=list[FeedItemOut])
@limiter.limit("300/hour")
def personalized_feed(
    request: Request,
    ignore_preferences: bool = False,
    # Narrowing for this visit only, on top of saved preferences. Browsing
    # today's remote roles should not mean editing — and saving — the settings
    # that also drive the digest and autopilot.
    remote_only: bool = False,
    q: str | None = Query(default=None, max_length=100),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_job_seeker),
    db: Session = Depends(get_db),
) -> list[FeedItemOut]:
    """This user's slice of the shared pool, best-scoring first.

    Supply is central — one pool fed by the operator's alert mailboxes — so
    what makes a feed personal is entirely the preference filter plus the
    per-user fit scores. `ignore_preferences` is the escape hatch for someone
    who wants to see everything without having to clear their settings.
    """
    prefs = preferences.get_or_create(db, current_user)
    query = preferences.feed_query(db, None if ignore_preferences else prefs)

    if remote_only:
        query = query.filter(Job.is_remote.is_(True))
    if q and q.strip():
        # Title, company and location: the three things someone scanning a
        # feed actually types. Not the description — matching on body text
        # returns jobs whose connection to the search is invisible on the card.
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(Job.title.ilike(term), Job.company_name.ilike(term), Job.location.ilike(term))
        )

    # Left join so an unscored job still appears; it just sorts below scored
    # ones instead of vanishing until the next scoring run.
    jobs = (
        query.outerjoin(JobMatch, (JobMatch.job_id == Job.id) & (JobMatch.user_id == current_user.id))
        # Explicit NULLS LAST: Postgres puts nulls first under DESC, SQLite last,
        # so without this the unscored jobs lead the feed in production only.
        .order_by(nulls_last(desc(JobMatch.fit_score)), desc(Job.is_featured), desc(Job.created_at))
        .offset(skip)
        .limit(limit)
        .all()
    )
    if not jobs:
        return []

    job_ids = [job.id for job in jobs]
    matches = {
        m.job_id: m
        for m in db.query(JobMatch)
        .filter(JobMatch.user_id == current_user.id, JobMatch.job_id.in_(job_ids))
        .all()
    }
    applications = {
        app.job_id: app
        for app in db.query(Application)
        .filter(Application.candidate_id == current_user.id, Application.job_id.in_(job_ids))
        .all()
    }
    # Paid-for unlocks as well as applications: both are commitments that
    # earn the full listing.
    unlocked = unlocking.unlocked_ids(db, current_user, job_ids)
    outreached = {
        job_id
        for (job_id,) in db.query(Outreach.job_id)
        .filter(
            Outreach.user_id == current_user.id,
            Outreach.job_id.in_(job_ids),
            Outreach.status == OutreachStatus.sent,
        )
        .all()
    }

    return [
        FeedItemOut(
            job=job_out_for(job, current_user, unlocked),
            fit_score=matches[job.id].fit_score if job.id in matches else None,
            fit_reason=matches[job.id].reason if job.id in matches else None,
            applied=job.id in applications,
            concierge_status=(
                applications[job.id].concierge_status.value
                if job.id in applications and applications[job.id].concierge_status is not None
                else None
            ),
            outreach_sent=job.id in outreached,
        )
        for job in jobs
    ]


@router.get("/employer/mine", response_model=list[JobOut])
def list_my_jobs(
    current_user: User = Depends(require_employer),
    db: Session = Depends(get_db),
) -> list[Job]:
    return (
        db.query(Job)
        .filter(Job.employer_id == current_user.id)
        .order_by(desc(Job.created_at))
        .all()
    )


@router.get("/{job_id}", response_model=JobOut)
@limiter.limit("240/hour")
def get_job(
    request: Request,
    job_id: uuid.UUID,
    current_user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> JobOut:
    """Redacted for the same viewers as the feed.

    This route took no user at all, so everything the feed withheld could be
    read straight back out of it by id — which made the feed's redaction
    decorative.
    """
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    return job_out_for(job, current_user, unlocking.unlocked_ids(db, current_user, [job_id]))


def _get_owned_job(job_id: uuid.UUID, current_user: User, db: Session) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if current_user.role != UserRole.admin and job.employer_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized to modify this job")
    return job


@router.put("/{job_id}", response_model=JobOut)
def update_job(
    job_id: uuid.UUID,
    payload: JobUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Job:
    job = _get_owned_job(job_id, current_user, db)

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(job, field, value)

    # Editing an active listing sends it back for re-approval unless auto-approve is on.
    if updates and not settings.AUTO_APPROVE_JOBS:
        job.status = JobStatus.pending

    db.commit()
    db.refresh(job)
    return job


@router.delete("/{job_id}", status_code=204)
def delete_job(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    job = _get_owned_job(job_id, current_user, db)
    db.delete(job)
    db.commit()


@router.post("/{job_id}/unlock", response_model=JobOut)
@limiter.limit("60/hour")
def unlock_job(
    request: Request,
    job_id: uuid.UUID,
    current_user: User = Depends(require_job_seeker),
    db: Session = Depends(get_db),
) -> JobOut:
    """Spend credits to see one listing in full.

    Returns the job either way, so the client renders the unlocked version
    from the response rather than guessing and refetching.
    """
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    try:
        unlocking.unlock(db, current_user, job)
    except unlocking.InsufficientCredits as e:
        raise HTTPException(status_code=402, detail=str(e))

    return job_out_for(job, current_user, unlocking.unlocked_ids(db, current_user, [job_id]))
