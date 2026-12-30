import re
import uuid

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import require_admin
from app.db.base import get_db
from app.models.alert_mailbox import AlertMailbox
from app.models.alert_sender import AlertSender
from app.models.application import Application
from app.models.email_sync_run import EmailSyncRun
from app.models.credit_ledger import CreditLedgerEntry
from app.models.resume import Resume
from app.models.enums import ConciergeStatus, JobStatus, OutreachStatus, SubscriptionTier, UserRole
from app.models.ingestion_run import IngestionRun
from app.models.job import Job
from app.models.outreach import Outreach
from app.schemas.job import JobOut, JobRejectRequest, job_out_for
from app.models.user import User
from app.schemas.application import (
    ApplicationOut,
    ApplicationStatusAdminUpdate,
    ConciergeQueueItem,
    ConciergeUpdate,
)
from app.schemas.mailbox import (
    AlertSenderCreate,
    AlertSenderOut,
    MailboxOut,
    MailboxSyncResult,
    MailboxTestResult,
    MailboxUpdate,
    MailboxUpsert,
)
from app.schemas.user import ManualGrantIn, UserAdminOut, UserOut
from app.services import alert_mailboxes, billing, concierge, ghost_detection, growth, integration_checks, job_import
from app.services.imap_client import ImapError
from app.services.aggregation import ingest_all

settings = get_settings()

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/users", response_model=list[UserAdminOut])
def list_users(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    plan: SubscriptionTier | None = None,
    paid: bool | None = None,
    role: UserRole | None = None,
    q: str | None = Query(default=None, max_length=120),
    sort: str = Query(default="newest", pattern="^(newest|oldest|spend|credits|name)$"),
    days: int | None = Query(default=None, ge=1, le=366),
    dated_by: str = Query(default="joined", pattern="^(joined|bought)$"),
    db: Session = Depends(get_db),
) -> list[UserAdminOut]:
    """The user list, sliceable by what they are worth and what they bought.

    `plan` is the tier they are on now. `paid` is whether they have ever
    bought anything, which is a different question: someone whose 30-day
    pass has lapsed is back on free and still a customer, and a list that
    could only filter by tier would file them with people who have never
    paid a penny.

    `days` narrows to a period, and `dated_by` says which date it means —
    these are different questions and both get asked. "Joined" with
    paid=true is how many of last week's signups have bought anything,
    which is what an ad is judged on. "Bought" is who gave you money that
    week, whenever they first arrived, which is who to thank or chase.
    Asked for explicitly rather than defaulted silently, because a list
    quietly answering the other one looks like missing customers.

    Buying history is fetched for the page in one query rather than per row,
    because fifty rows would otherwise be fifty round trips to say the same
    thing.
    """
    since = growth.reporting_window_start(days) if days else None
    query = db.query(User)

    if plan is not None:
        query = query.filter(User.subscription_tier == plan)
    if role is not None:
        query = query.filter(User.role == role)
    if q:
        # Escaped: an admin searching for a literal % should not match every
        # row in the table.
        safe = q.strip()
        for ch in ("\\", "%", "_"):
            safe = safe.replace(ch, f"\\{ch}")
        term = f"%{safe}%"
        query = query.filter(
            or_(User.email.ilike(term, escape="\\"), User.full_name.ilike(term, escape="\\"))
        )
    if paid is not None:
        buyers = select(CreditLedgerEntry.user_id).where(growth.is_a_sale())
        query = query.filter(User.id.in_(buyers) if paid else ~User.id.in_(buyers))

    if since is not None:
        if dated_by == "bought":
            recent_buyers = select(CreditLedgerEntry.user_id).where(
                growth.is_a_sale(), CreditLedgerEntry.created_at >= since
            )
            query = query.filter(User.id.in_(recent_buyers))
        else:
            query = query.filter(User.created_at >= since)

    order = {
        "newest": desc(User.created_at),
        "oldest": User.created_at.asc(),
        "credits": desc(User.ai_credits),
        "name": User.full_name.asc(),
    }
    # Spend lives in the ledger, not on the user, so it is sorted after the
    # page is assembled. That means it orders within the page rather than
    # across the whole table — stated here because a sort that silently
    # means something narrower than it says is a trap.
    users = (
        query.order_by(order.get(sort, desc(User.created_at)))
        .offset(skip)
        .limit(limit)
        .all()
    )

    history = growth.purchases_for(db, [u.id for u in users])
    rows = [
        UserAdminOut(
            **UserOut.model_validate(u).model_dump(),
            purchases=history.get(u.id, {}).get("purchases", 0),
            spend=history.get(u.id, {}).get("spend"),
            spend_minor=history.get(u.id, {}).get("spend_minor", 0),
            last_item=history.get(u.id, {}).get("last_item"),
            last_purchase_at=history.get(u.id, {}).get("last_purchase_at"),
        )
        for u in users
    ]
    if sort == "spend":
        rows.sort(key=lambda r: (-r.spend_minor, -r.purchases))
    return rows


@router.get("/purchases")
def purchases(
    days: int | None = Query(default=None, ge=1, le=366),
    db: Session = Depends(get_db),
) -> dict:
    """What has been sold, by item.

    Read from what was recorded at the time of sale rather than worked out
    from the current price list: the packs were repriced and a plan's credit
    grant changed within a week of launch, so today's settings would
    misreport every earlier sale.

    `days` counts back inclusive of today, in the reporting timezone, so a
    range here spans the same days as the signup tiles. Omitted, it is every
    sale ever.
    """
    return growth.purchase_report(db, days=days)


@router.put("/users/{user_id}/approve", response_model=UserOut)
def approve_user(user_id: uuid.UUID, db: Session = Depends(get_db)) -> User:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_approved = True
    db.commit()
    db.refresh(user)
    return user


@router.post("/users/{user_id}/grant", response_model=UserOut)
def grant_plan(
    user_id: uuid.UUID,
    payload: ManualGrantIn,
    db: Session = Depends(get_db),
) -> User:
    """Give a user the plan they paid for when the webhook did not arrive.

    Payments land by webhook, and a webhook can fail to arrive — the server
    was restarting, the disk was full, the delivery was never retried far
    enough. The customer has paid either way, and until now the only way to
    put it right was editing the database by hand, which records nothing,
    reports nothing, and is not available to someone who cannot get a shell.

    This goes down exactly the path the webhook would have taken, so the
    rescued sale is indistinguishable from one that worked: same tier, same
    expiry, same credits, and a ledger row carrying the real amount so the
    sales report counts it.
    """
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if payload.tier == SubscriptionTier.free:
        raise HTTPException(
            status_code=400,
            detail="Granting the free tier is not a payment. Use this for Pro or Elite.",
        )

    billing.grant_pass(
        db, user, payload.tier,
        days=payload.days,
        reference=payload.reference.strip(),
        amount=payload.amount,
        currency=payload.currency,
    )
    db.refresh(user)
    return user


@router.put("/users/{user_id}/suspend", response_model=UserOut)
def suspend_user(user_id: uuid.UUID, db: Session = Depends(get_db)) -> User:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_suspended = True
    db.commit()
    db.refresh(user)
    return user


@router.get("/jobs/pending", response_model=list[JobOut])
def list_pending_jobs(db: Session = Depends(get_db)) -> list[Job]:
    return db.query(Job).filter(Job.status == JobStatus.pending).order_by(desc(Job.created_at)).all()


class JobSlugIn(BaseModel):
    """The name the landing page knows this job by, or nothing."""

    slug: str | None = Field(default=None, max_length=80)


@router.put("/jobs/{job_id}/slug", response_model=JobOut)
def set_job_slug(
    job_id: uuid.UUID,
    payload: JobSlugIn,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> JobOut:
    """Point an advertised name at this job, or take the name away.

    Set by hand rather than derived from the title, because the advert is
    written before the listing is imported and a slug generated from a
    title would change when somebody fixed a typo in it, detaching every ad
    pointing at it.
    """
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    slug = (payload.slug or "").strip().lower() or None
    if slug and not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,79}", slug):
        raise HTTPException(
            status_code=400,
            detail="A slug is lowercase letters, numbers and hyphens, as written on the landing page.",
        )
    if slug:
        taken = db.query(Job).filter(Job.slug == slug, Job.id != job_id).first()
        if taken:
            raise HTTPException(
                status_code=409,
                detail=f"'{slug}' already points at {taken.title}. One advertised name, one job.",
            )

    job.slug = slug
    db.commit()
    db.refresh(job)
    return job_out_for(job, current_user, {job.id})


@router.put("/jobs/{job_id}/approve", response_model=JobOut)
def approve_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.status = JobStatus.active
    job.rejection_reason = None
    db.commit()
    db.refresh(job)
    return job


@router.put("/jobs/{job_id}/reject", response_model=JobOut)
def reject_job(job_id: uuid.UUID, payload: JobRejectRequest, db: Session = Depends(get_db)) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.status = JobStatus.rejected
    job.rejection_reason = payload.reason
    db.commit()
    db.refresh(job)
    return job


@router.post("/jobs/aggregate")
def trigger_aggregation(db: Session = Depends(get_db)) -> dict:
    """Manually run the aggregation pipeline on demand (also runs daily via the scheduler)."""
    return ingest_all(db)


@router.post("/jobs/rescan-ghosts")
def trigger_ghost_rescan(db: Session = Depends(get_db)) -> dict:
    """Re-score every job for ghost signals (also runs daily via the scheduler)."""
    return ghost_detection.rescan_all(db)


@router.get("/jobs/aggregation-runs")
def list_aggregation_runs(
    limit: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict]:
    runs = db.query(IngestionRun).order_by(desc(IngestionRun.started_at)).limit(limit).all()
    return [
        {
            "id": str(r.id),
            "source": r.source,
            "status": r.status,
            "fetched_count": r.fetched_count,
            "inserted_count": r.inserted_count,
            "error": r.error,
            "started_at": r.started_at,
            "finished_at": r.finished_at,
        }
        for r in runs
    ]


@router.put("/users/{user_id}/test-account", response_model=UserOut)
def set_test_account(user_id: uuid.UUID, is_test: bool, db: Session = Depends(get_db)) -> User:
    """Mark an account as ours, or unmark it, so the signup counts skip it.

    The email patterns catch the obvious ones. This is for the rest: an
    account made from an ordinary address while testing the product, which
    no pattern can tell from a customer and which would otherwise be counted
    as one.
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_test = is_test
    db.commit()
    db.refresh(user)
    return user


@router.get("/analytics")
def get_analytics(db: Session = Depends(get_db)) -> dict:
    """Consolidated business + ops health — the equivalent of JobQuick's
    analytics endpoint, extended with the ingestion/outreach visibility
    that endpoint never had because its supply and outreach were fake."""
    total_users = db.query(User).count()
    job_seekers = db.query(User).filter(User.role == UserRole.job_seeker).count()
    employers = db.query(User).filter(User.role == UserRole.employer).count()
    pro_count = db.query(User).filter(User.subscription_tier == SubscriptionTier.pro).count()
    elite_count = db.query(User).filter(User.subscription_tier == SubscriptionTier.elite).count()

    total_jobs = db.query(Job).count()
    active_jobs = db.query(Job).filter(Job.status == JobStatus.active).count()
    featured_jobs = db.query(Job).filter(Job.is_featured.is_(True)).count()
    aggregated_jobs = db.query(Job).filter(Job.source != "internal").count()

    total_applications = db.query(Application).count()

    total_outreach = db.query(Outreach).count()
    sent_outreach = db.query(Outreach).filter(Outreach.status == OutreachStatus.sent).count()

    recent_runs = db.query(IngestionRun).order_by(desc(IngestionRun.started_at)).limit(30).all()
    ingestion_success_rate = (
        sum(1 for r in recent_runs if r.status == "success") / len(recent_runs) if recent_runs else None
    )

    return {
        "users": {
            "total": total_users, "job_seekers": job_seekers, "employers": employers,
            "pro": pro_count, "elite": elite_count,
        },
        "jobs": {
            "total": total_jobs, "active": active_jobs, "featured": featured_jobs, "aggregated": aggregated_jobs,
        },
        "applications": {"total": total_applications},
        "outreach": {
            "total": total_outreach, "sent": sent_outreach,
            "success_rate": (sent_outreach / total_outreach) if total_outreach else None,
        },
        "ingestion_health": {
            "recent_runs_checked": len(recent_runs), "success_rate": ingestion_success_rate,
        },
        # Signups, and which ad produced them. Job seekers only, with our
        # own test accounts left out: the first week of a campaign must not
        # be measured against a number the owner produced themselves.
        "growth": growth.signup_report(db),
        "revenue": {
            "monthly_recurring_estimate": round(pro_count * settings.PRO_PRICE + elite_count * settings.ELITE_PRICE, 2),
            "currency": settings.BILLING_CURRENCY,
            "pro_subs": pro_count, "elite_subs": elite_count,
        },
    }


@router.post("/jobs/import")
async def import_jobs(
    file: UploadFile = File(...),
    market: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """Load a batch of listings from a CSV.

    The alert mailboxes are a trickle — one model call per email, a few
    listings in each, arriving on the boards' schedule rather than ours — and
    no amount of filtering turns nineteen Nigerian jobs into a market. This
    is how real listings go in today while a fetcher for each board is
    built.

    Needs a title and a URL per row; company, location, salary, description,
    market, lane and remote are used when present. Rows go through the same
    normalisation as every other source, so an imported job behaves exactly
    like one from a board API rather than being a second kind of job nobody
    remembers the rules for.
    """
    raw = await file.read()
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if len(raw) > max_bytes:
        raise HTTPException(status_code=400, detail=f"File too large (max {settings.MAX_UPLOAD_SIZE_MB}MB)")

    try:
        rows = job_import.parse_csv(raw)
    except job_import.ImportError_ as e:
        raise HTTPException(status_code=400, detail=str(e))

    return job_import.import_rows(db, rows, default_market=(market or None))


@router.get("/supply")
def supply_breakdown(db: Session = Depends(get_db)) -> dict:
    """Where the live pool actually came from, and how much of it is placeable.

    "It is not pulling from my alerts" is not answerable from the sync runs
    alone: a run reports what it read, not what survived into the pool, and a
    mailbox that reads forty messages and recognises none of them reports
    success. This counts the jobs themselves, grouped by the source that
    produced them — `email-linkedin`, `email-jobberman`, `remotive` — so the
    email bridge's contribution is a number rather than an inference.

    The eligibility block is the other half of the same question. A job with
    no `restricted_to` is treated by the feed as open to everybody, so a large
    `remote_unrestricted` count next to a small `restricted` one means the
    geography has not been derived properly and the filter is being fed
    nulls — which looks exactly like the filter not working.
    """
    def _counts(column):
        return [
            {"name": value or "(none)", "active": count}
            for value, count in db.query(column, func.count(Job.id))
            .filter(Job.status == JobStatus.active)
            .group_by(column)
            .order_by(desc(func.count(Job.id)))
            .all()
        ]

    active = db.query(Job).filter(Job.status == JobStatus.active)
    from_email = active.filter(Job.source.like("email-%")).count()

    return {
        "by_source": _counts(Job.source),
        "by_market": _counts(Job.market),
        "totals": {
            "active": active.count(),
            "from_alert_mailboxes": from_email,
            "from_job_boards": active.filter(~Job.source.like("email-%")).count(),
        },
        "eligibility": {
            "restricted": active.filter(Job.restricted_to.isnot(None)).count(),
            # Open to anybody, anywhere — the only listings a user with no
            # right to work in the job's country can actually take.
            "remote_unrestricted": active.filter(
                Job.restricted_to.is_(None), Job.is_remote.is_(True)
            ).count(),
            # Neither remote nor placed: invisible to every eligibility filter
            # except a location match, and usually a sign of missing geography.
            "no_geography": active.filter(
                Job.restricted_to.is_(None), Job.is_remote.is_(False)
            ).count(),
        },
        "mailboxes": {
            "configured": db.query(AlertMailbox).count(),
            "active": db.query(AlertMailbox).filter(AlertMailbox.is_active.is_(True)).count(),
        },
    }


@router.get("/email-sync-runs")
def list_email_sync_runs(
    limit: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Health of every alert-mailbox sync, newest first.

    Mailbox rows are named, because these are the operator's own inboxes and
    naming them is the point. Legacy rows from when users mined their own
    inboxes are still listed but carry only a user id, never an address.
    """
    runs = db.query(EmailSyncRun).order_by(desc(EmailSyncRun.started_at)).limit(limit).all()
    mailbox_labels = {m.id: m.label for m in db.query(AlertMailbox).all()}
    return [
        {
            "id": str(r.id),
            "mailbox_id": str(r.mailbox_id) if r.mailbox_id else None,
            "mailbox": mailbox_labels.get(r.mailbox_id),
            "user_id": str(r.user_id) if r.user_id else None,
            "status": r.status,
            "fetched_count": r.fetched_count,
            "extracted_count": r.extracted_count,
            "inserted_count": r.inserted_count,
            "error": r.error,
            "started_at": r.started_at,
            "finished_at": r.finished_at,
        }
        for r in runs
    ]


# ---------- alert mailboxes: the shared supply every user's feed is drawn from ----------

@router.get("/mailboxes", response_model=list[MailboxOut])
def list_mailboxes(db: Session = Depends(get_db)) -> list[AlertMailbox]:
    return alert_mailboxes.with_counts(
        db, db.query(AlertMailbox).order_by(AlertMailbox.market, AlertMailbox.label).all()
    )


@router.put("/mailboxes", response_model=MailboxOut)
def upsert_mailbox(
    payload: MailboxUpsert,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AlertMailbox:
    """Add a mailbox, or update the one already on that address.

    PUT rather than POST because it is idempotent on the email address:
    re-submitting is how an operator rotates a password or moves hosts.
    """
    try:
        return alert_mailboxes.upsert_mailbox(
            db,
            admin_id=current_user.id,
            email_address=payload.email_address,
            market=payload.market,
            imap_host=payload.imap_host,
            imap_port=payload.imap_port,
            imap_username=payload.imap_username,
            imap_password=payload.imap_password,
            imap_use_ssl=payload.imap_use_ssl,
            imap_folder=payload.imap_folder,
            label=payload.label,
            lanes=payload.lanes,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _get_mailbox(mailbox_id: uuid.UUID, db: Session) -> AlertMailbox:
    mailbox = db.get(AlertMailbox, mailbox_id)
    if not mailbox:
        raise HTTPException(status_code=404, detail="Mailbox not found")
    return mailbox


@router.post("/mailboxes/{mailbox_id}/test", response_model=MailboxTestResult)
def test_mailbox(mailbox_id: uuid.UUID, db: Session = Depends(get_db)) -> MailboxTestResult:
    """Log in and open the folder, nothing more.

    Exists so an operator finds out a password is wrong while they are looking
    at the form, rather than from an empty feed the next morning.
    """
    try:
        alert_mailboxes.test_connection(_get_mailbox(mailbox_id, db))
    except ImapError as e:
        return MailboxTestResult(ok=False, detail=str(e))
    return MailboxTestResult(ok=True, detail="Connected and opened the folder successfully")


@router.patch("/mailboxes/{mailbox_id}", response_model=MailboxOut)
def update_mailbox(
    mailbox_id: uuid.UUID,
    payload: MailboxUpdate,
    db: Session = Depends(get_db),
) -> AlertMailbox:
    mailbox = _get_mailbox(mailbox_id, db)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(mailbox, field, value)
    db.commit()
    db.refresh(mailbox)
    return mailbox


@router.delete("/mailboxes/{mailbox_id}", status_code=204)
def delete_mailbox(mailbox_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """Removes the mailbox and its stored credentials.

    Jobs it already ingested stay — they are real listings, and deleting a
    mailbox shouldn't empty the feed of everyone matched to them.
    """
    alert_mailboxes.delete_mailbox(db, _get_mailbox(mailbox_id, db))


@router.post("/mailboxes/{mailbox_id}/sync", response_model=MailboxSyncResult)
def sync_mailbox(mailbox_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    return alert_mailboxes.sync_mailbox(db, _get_mailbox(mailbox_id, db))


@router.post("/mailboxes/sync", response_model=list[MailboxSyncResult])
def sync_all_mailboxes(db: Session = Depends(get_db)) -> list[dict]:
    return alert_mailboxes.sync_all_mailboxes(db)


# ---------- alert senders: which domains count as job alerts ----------

@router.get("/alert-senders", response_model=list[AlertSenderOut])
def list_alert_senders(db: Session = Depends(get_db)) -> list[AlertSender]:
    return db.query(AlertSender).order_by(AlertSender.note, AlertSender.domain).all()


@router.post("/alert-senders", response_model=AlertSenderOut, status_code=201)
def add_alert_sender(
    payload: AlertSenderCreate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AlertSender:
    """Adding a board takes effect on the next sync — no redeploy.

    Re-adding an existing domain returns it rather than erroring: the natural
    way to reach this is from a mailbox reporting an unrecognised sender, and
    clicking twice should not be a failure.
    """
    existing = db.query(AlertSender).filter(AlertSender.domain == payload.domain).first()
    if existing:
        return existing

    sender = AlertSender(domain=payload.domain, note=payload.note, added_by_id=current_user.id)
    db.add(sender)
    db.commit()
    db.refresh(sender)
    return sender


@router.delete("/alert-senders/{sender_id}", status_code=204)
def delete_alert_sender(sender_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """Removing a domain stops future mail from it being read. Jobs already
    ingested stay — they are real listings."""
    sender = db.get(AlertSender, sender_id)
    if not sender:
        raise HTTPException(status_code=404, detail="Sender not found")
    db.delete(sender)
    db.commit()


# ---------- integrations: does each key actually work ----------

@router.get("/integrations")
def integration_status() -> list[dict]:
    """Runs every check for real.

    Slower than reading config, deliberately: "the string is non-empty" was
    never the question, and a rotated key looks identical to a working one
    until a user hits the feature.
    """
    return [
        {"name": r.name, "configured": r.configured, "ok": r.ok, "detail": r.detail}
        for r in integration_checks.run_all()
    ]


@router.post("/integrations/{name}/test")
def test_integration(name: str) -> dict:
    check = integration_checks.CHECKS.get(name)
    if check is None:
        raise HTTPException(status_code=404, detail=f"No such integration: {name}")
    result = check()
    return {"name": result.name, "configured": result.configured, "ok": result.ok, "detail": result.detail}


# ---------- concierge: applications a person files on a user's behalf ----------

@router.get("/concierge", response_model=list[ConciergeQueueItem])
def concierge_queue(
    status: ConciergeStatus | None = ConciergeStatus.queued,
    plan: SubscriptionTier | None = None,
    paid: bool | None = None,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[ConciergeQueueItem]:
    """The work queue, oldest first. Pass status=null for everything.

    Each row carries the job, the link, the address to apply under and the
    letter already written for it — chasing those across three pages is how
    a queue stops getting worked.
    """
    rows = (
        db.query(Application, User, Job)
        .join(User, Application.candidate_id == User.id)
        .join(Job, Application.job_id == Job.id)
        .filter(Application.is_concierge.is_(True))
    )
    if status is not None:
        rows = rows.filter(Application.concierge_status == status)
    # Who is waiting matters as much as what they asked for: an Elite
    # account's queued application and a lapsed one's are not the same
    # piece of work, and the queue could not tell them apart.
    if plan is not None:
        rows = rows.filter(User.subscription_tier == plan)
    if paid is not None:
        buyers = select(CreditLedgerEntry.user_id).where(growth.is_a_sale())
        rows = rows.filter(User.id.in_(buyers) if paid else ~User.id.in_(buyers))

    found = rows.order_by(Application.created_at).all()
    # One query for the names of everyone holding a row, rather than one per
    # row: a queue page should not cost fifty round trips to say who is busy.
    # One query for everyone's CV rather than one per row. The bytes are
    # deliberately not loaded — only whether there are any — because a queue
    # page would otherwise drag fifty documents across the wire to draw a
    # download button.
    seeker_ids = {u.id for _, u, _ in found}
    cvs = {
        r.user_id: (r.file_name, r.has_file, r.raw_text)
        for r in (
            db.query(
                Resume.user_id,
                Resume.file_name,
                (Resume.file_bytes.isnot(None)).label("has_file"),
                Resume.raw_text,
            )
            .filter(Resume.user_id.in_(seeker_ids), Resume.is_primary.is_(True))
            .all()
            if seeker_ids
            else []
        )
    }
    holder_ids = {a.handled_by_id for a, _, _ in found if a.handled_by_id}
    holders = {
        u.id: (u.full_name or u.email)
        for u in (db.query(User).filter(User.id.in_(holder_ids)).all() if holder_ids else [])
    }

    return [
        ConciergeQueueItem(
            id=application.id,
            created_at=application.created_at,
            concierge_status=application.concierge_status,
            filed_via=application.filed_via,
            claimed_by=(
                (holders.get(application.handled_by_id) or "another admin")
                if concierge.claim_is_live(application)
                else None
            ),
            claimed_by_me=(
                concierge.claim_is_live(application)
                and application.handled_by_id == current_user.id
            ),
            concierge_note=application.concierge_note,
            submitted_at=application.submitted_at,
            candidate_id=user.id,
            candidate_name=user.full_name,
            candidate_email=user.email,
            concierge_email=user.concierge_email,
            suggested_concierge_email=concierge.suggest_concierge_email(user),
            job_id=job.id,
            job_title=job.title,
            company_name=job.company_name,
            job_location=job.location,
            source=job.source,
            source_url=job.source_url,
            apply_url=job.apply_url,
            cover_letter=application.cover_letter,
            cv_file_name=(cvs.get(user.id) or (None, None, None))[0],
            has_cv_file=bool((cvs.get(user.id) or (None, None, None))[1]),
            cv_text=(cvs.get(user.id) or (None, None, None))[2],
            tailored_bullets=list(application.tailored_bullets),
        )
        for application, user, job in found
    ]


@router.patch("/concierge/{application_id}", response_model=ApplicationOut)
def update_concierge(
    application_id: uuid.UUID,
    payload: ConciergeUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Application:
    application = db.get(Application, application_id)
    if not application or not application.is_concierge:
        raise HTTPException(status_code=404, detail="Concierge application not found")

    if payload.concierge_email is not None:
        # Set here because creating the mailbox is part of filing the first
        # one, and making the admin go to another page to record it is how
        # it ends up never recorded.
        candidate = db.get(User, application.candidate_id)
        candidate.concierge_email = payload.concierge_email.strip() or None

    return concierge.mark(
        db, application, current_user,
        concierge_status=payload.concierge_status, note=payload.note,
        filed_via=payload.filed_via,
    )


@router.get("/concierge/{application_id}/cv")
def concierge_cv(
    application_id: uuid.UUID,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Response:
    """The candidate's CV, for the person filing their application.

    Reached through the application rather than the user, so the queue is
    the only way in: an admin fetching a CV is doing it because a row asked
    them to, and the URL says which row.
    """
    application = db.get(Application, application_id)
    if not application or not application.is_concierge:
        raise HTTPException(status_code=404, detail="Concierge application not found")

    resume = (
        db.query(Resume)
        .filter(Resume.user_id == application.candidate_id, Resume.is_primary.is_(True))
        .first()
    )
    if not resume or not resume.file_bytes:
        raise HTTPException(
            status_code=404,
            detail="No CV file for this candidate — they uploaded before we kept the document.",
        )

    name = (resume.file_name or "cv.pdf").replace('"', "")
    return Response(
        content=resume.file_bytes,
        media_type=resume.content_type or "application/octet-stream",
        # attachment, not inline: a browser rendering somebody's CV in a tab
        # is one stray screen-share away from being a problem.
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post("/concierge/{application_id}/claim", response_model=ApplicationOut)
def claim_concierge(
    application_id: uuid.UUID,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Application:
    """Take a row so two people do not fill the same form.

    A claim holds for thirty minutes and then lapses, so a row cannot be
    locked for the day by somebody who closed their laptop mid-application.
    """
    application = db.get(Application, application_id)
    if not application or not application.is_concierge:
        raise HTTPException(status_code=404, detail="Concierge application not found")
    try:
        return concierge.claim(db, application, current_user)
    except ValueError as exc:
        # 409, not 400: the request was fine, the row is taken.
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/concierge/{application_id}/release", response_model=ApplicationOut)
def release_concierge(
    application_id: uuid.UUID,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Application:
    """Put a row back without filing it."""
    application = db.get(Application, application_id)
    if not application or not application.is_concierge:
        raise HTTPException(status_code=404, detail="Concierge application not found")
    return concierge.release(db, application)


@router.patch("/concierge/{application_id}/status", response_model=ApplicationOut)
def update_concierge_employer_status(
    application_id: uuid.UUID,
    payload: ApplicationStatusAdminUpdate,
    db: Session = Depends(get_db),
) -> Application:
    """Employer-side progress. For a concierge application the replies reach
    the address we applied under, not the user's own inbox, so this is the
    only way that news gets back to them."""
    application = db.get(Application, application_id)
    if not application or not application.is_concierge:
        raise HTTPException(status_code=404, detail="Concierge application not found")

    application.status = payload.status
    if payload.note is not None:
        application.concierge_note = payload.note.strip() or None
    db.commit()
    db.refresh(application)
    return application
