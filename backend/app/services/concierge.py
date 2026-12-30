"""Filing an application on a site we cannot submit to.

An aggregated listing lives behind someone else's form. Until now the only
honest thing to offer was a link out — which hands the user back the exact
work the product exists to remove: opening thirty tabs and retyping the
same details into thirty different forms.

So the user says "apply", and a person at JobQuick AI files it for them, under
an address created for that user. From the user's side it is one click and
a status that moves. From ours it is a queue.

Nothing here pretends to be automatic. The application is `queued` until
somebody has actually submitted it, and the user sees that word.
"""

from datetime import datetime, timedelta, timezone
import logging

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.application import Application
from app.models.application_draft import ApplicationDraft
from app.models.enums import ConciergeStatus, FilingChannel, SubscriptionTier
from app.models.job import Job
from app.models.user import User
from app.services import notifications, tailoring
from app.services import entitlements
from app.services.credits import adjust_credits, can_afford

logger = logging.getLogger(__name__)
settings = get_settings()


class ConciergeError(Exception):
    """A refusal the user can act on, not a breakage."""


class AllowanceExhausted(ConciergeError):
    pass


class InsufficientCredits(ConciergeError):
    pass


def used_allowance(db: Session, user: User) -> int:
    """How many the user has ever asked for. Lifetime, not monthly: the free
    allowance is a taste of the feature, and resetting it monthly would make
    it a plan rather than a sample."""
    return (
        db.query(func.count(Application.id))
        .filter(Application.candidate_id == user.id, Application.is_concierge.is_(True))
        .scalar()
        or 0
    )


def allowance_remaining(db: Session, user: User) -> int | None:
    """None means unlimited — Elite is bounded by credits alone."""
    if user.subscription_tier == SubscriptionTier.elite:
        return None
    return max(0, settings.CONCIERGE_FREE_ALLOWANCE - used_allowance(db, user))


def check_can_request(db: Session, user: User) -> None:
    """Raises the specific refusal, so the UI can say which wall was hit.

    Checked before anything is written or charged: a user told "you have no
    credits" after being charged would be right to be angry.
    """
    # Before the allowance and before the credits: this one is a person
    # filing a form by hand, which does not get cheaper with volume, and a
    # free account that could buy it would be the most expensive kind of
    # signup there is.
    try:
        entitlements.require_paid(db, user, "Applying on your behalf")
    except entitlements.PaymentRequired as e:
        raise InsufficientCredits(str(e))

    remaining = allowance_remaining(db, user)
    if remaining is not None and remaining <= 0:
        raise AllowanceExhausted(
            f"You have used all {settings.CONCIERGE_FREE_ALLOWANCE} of your concierge applications. "
            f"Elite removes the limit."
        )
    if not can_afford(user, settings.CONCIERGE_CREDIT_COST):
        raise InsufficientCredits(
            f"Applying for you costs {settings.CONCIERGE_CREDIT_COST} credits "
            f"and you have {user.ai_credits}."
        )


def request(db: Session, user: User, job: Job) -> Application:
    """Queue an application for someone to file. Charges on success only."""
    check_can_request(db, user)

    draft = (
        db.query(ApplicationDraft)
        .filter(ApplicationDraft.user_id == user.id, ApplicationDraft.job_id == job.id)
        .first()
    )

    # Write one if they have not already. Filing an untailored application
    # is what a person does for themselves in a hurry; it is not what they
    # paid us for, and until now fifteen credits bought a form filled from a
    # raw CV unless they had separately spent ten more on a letter. Most
    # will not have, so the premium thing was worse than doing it by hand.
    #
    # Never fatal. A model that is down or out of credit must not swallow a
    # paid request — the application still queues, and whoever files it
    # writes the letter instead. The charge is for filing it, not for this.
    if draft is None and settings.CONCIERGE_WRITES_LETTER:
        try:
            draft = tailoring.generate(db, user, job, charge=False)
        except Exception:
            logger.warning(
                "Could not write a letter for user=%s job=%s; queuing without one",
                user.id, job.id, exc_info=True,
            )

    application = Application(
        job_id=job.id,
        candidate_id=user.id,
        candidate_name=user.full_name,
        candidate_email=user.email,
        cover_letter=draft.cover_letter if draft else None,
        tailored_bullets=list(draft.bullets) if draft else [],
        is_concierge=True,
        concierge_status=ConciergeStatus.queued,
    )
    db.add(application)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConciergeError("You have already applied to this job.")

    job.application_count += 1
    adjust_credits(db, user, action="concierge_apply", amount=-settings.CONCIERGE_CREDIT_COST)
    db.commit()
    db.refresh(application)

    _notify_admin(user, job)
    return application


def _notify_admin(user: User, job: Job) -> None:
    """Best-effort, and deliberately after the commit.

    The request is the user's; a mail server being down is ours. Letting a
    failed notification roll back a paid-for request would be charging
    someone for our outage.
    """
    if not settings.NOTIFY_ADMIN_ON_CONCIERGE:
        return
    try:
        notifications.alert_admin(
            f"Apply for {user.full_name}: {job.title}",
            f"{user.full_name} <{user.email}> asked us to apply.\n\n"
            f"{job.title} at {job.company_name or 'a company'} — {job.location}\n"
            f"{job.source_url or 'no link on the listing'}\n\n"
            f"Apply under: {user.concierge_email or suggest_concierge_email(user) + ' (not created yet)'}\n\n"
            f"Queue: {settings.FRONTEND_URL}/admin/concierge",
        )
    except Exception:
        # Never surfaced to the user — they did their part and were charged
        # for it; whether we managed to email ourselves is not their problem.
        logger.exception("Could not notify an admin about a concierge request")


def overdue(db: Session, *, hours: int | None = None) -> list[Application]:
    """Requests that have sat too long. The per-request email can be missed;
    this one keeps arriving until the queue is worked."""
    from datetime import datetime, timedelta, timezone

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours or settings.CONCIERGE_SLA_HOURS)
    return (
        db.query(Application)
        .filter(
            Application.is_concierge.is_(True),
            Application.concierge_status == ConciergeStatus.queued,
            Application.created_at < cutoff,
        )
        .order_by(Application.created_at)
        .all()
    )


def alert_on_backlog(db: Session) -> int:
    """Alert if anything has been waiting past the SLA. Returns how many.

    Silent when the queue is current: a daily "nothing to do" mail is how a
    daily alert stops being read, and this one has to be read.
    """
    waiting = overdue(db)
    if not waiting:
        return 0

    oldest = waiting[0].created_at
    notifications.alert_admin(
        f"{len(waiting)} application(s) still waiting to be filed",
        f"The oldest has been queued since {oldest:%Y-%m-%d %H:%M} UTC.\n\n"
        + "\n".join(f"- {a.candidate_name}: {a.job_id}" for a in waiting[:20])
        + f"\n\n{settings.FRONTEND_URL}/admin/concierge",
    )
    return len(waiting)


def queue(db: Session, *, status: ConciergeStatus | None = ConciergeStatus.queued) -> list[Application]:
    """What is waiting to be filed, oldest first — it is a work queue, so the
    person who has been waiting longest goes next."""
    q = db.query(Application).filter(Application.is_concierge.is_(True))
    if status is not None:
        q = q.filter(Application.concierge_status == status)
    return q.order_by(Application.created_at).all()


# How long a claim holds before anyone else may take the row.
#
# Long enough to find the listing, make an account and fill a long form;
# short enough that a row is not locked for the rest of the day by someone
# who closed their laptop. A claim that never expires is worse than no claim
# at all: the queue looks worked and nothing is moving.
CLAIM_HOLDS_FOR = timedelta(minutes=30)


def claim_is_live(application: Application, *, now: datetime | None = None) -> bool:
    """Whether somebody is still holding this row."""
    if application.claimed_at is None or application.handled_by_id is None:
        return False
    if application.concierge_status is not ConciergeStatus.queued:
        return False
    claimed = application.claimed_at
    if claimed.tzinfo is None:
        # SQLite hands back naive datetimes where Postgres hands back aware
        # ones. Comparing the two raises, which would make claiming work in
        # tests and fail in production, or the other way about.
        claimed = claimed.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - claimed < CLAIM_HOLDS_FOR


def claim(db: Session, application: Application, admin: User) -> Application:
    """Take a row so a second person does not fill the same form.

    Refuses only while someone else's claim is live. Re-claiming your own is
    allowed and pushes the clock out, because coming back to a row you are
    already working on should not be an error.
    """
    if claim_is_live(application) and application.handled_by_id != admin.id:
        raise ValueError("Someone else is already working on this one.")

    application.handled_by_id = admin.id
    application.claimed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(application)
    return application


def release(db: Session, application: Application) -> Application:
    """Put a row back in the queue without filing it."""
    application.claimed_at = None
    db.commit()
    db.refresh(application)
    return application


def mark(
    db: Session,
    application: Application,
    admin: User,
    *,
    concierge_status: ConciergeStatus,
    note: str | None = None,
    filed_via: FilingChannel | None = None,
) -> Application:
    """Record what the admin did, who did it, and how.

    Tells the user, too. They asked us to apply on their behalf and then heard
    nothing either way, which is the whole reason this queue felt broken from
    the outside as well as from the inside.
    """
    application.concierge_status = concierge_status
    application.handled_by_id = admin.id
    application.claimed_at = None  # done with it either way
    if filed_via is not None:
        application.filed_via = filed_via
    if note is not None:
        application.concierge_note = note.strip() or None
    if concierge_status is ConciergeStatus.submitted and application.submitted_at is None:
        application.submitted_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(application)
    _tell_the_user(db, application, concierge_status)
    return application


def _tell_the_user(
    db: Session, application: Application, status: ConciergeStatus
) -> None:
    """Say what actually happened, once it has actually happened.

    Never sent ahead of the work. An email saying an application has been
    filed, sent before it is filed, is a false statement to someone who paid
    for the thing it describes — they may stop applying elsewhere on the
    strength of it. The reassurance is worth having; it is worth having
    truthfully, when the row is marked, which is when this runs.

    Best-effort: a mail server that is down must not roll back the record of
    work that was genuinely done.
    """
    if status not in (ConciergeStatus.submitted, ConciergeStatus.blocked):
        return

    user = db.get(User, application.candidate_id)
    job = db.get(Job, application.job_id)
    if not user or not job:
        return

    where = f"{job.title} at {job.company_name}" if job.company_name else job.title
    if status is ConciergeStatus.submitted:
        subject = f"Filed: {where}"
        body = (
            f"Hi {(user.full_name or '').split(' ')[0] or 'there'},\n\n"
            f"Your application to {where} has been filed.\n\n"
            "If they reply to us, we will pass it straight on to you.\n\n"
            "— JobQuick AI"
        )
    else:
        reason = application.concierge_note or "we could not complete it"
        subject = f"Couldn't file: {where}"
        body = (
            f"Hi {(user.full_name or '').split(' ')[0] or 'there'},\n\n"
            f"We could not file your application to {where}: {reason}\n\n"
            "Your credits for it have not been used.\n\n"
            "— JobQuick AI"
        )

    try:
        notifications.send_email(user.email, subject, body)
    except Exception:
        logger.exception("Could not tell user=%s about application %s", user.id, application.id)


def suggest_concierge_email(user: User) -> str:
    """A starting point for the mailbox an admin creates, not an identity.

    First name, lowercased, non-letters stripped. Collisions are real — two
    Jennifers — so this is only ever a suggestion the admin edits, and the
    address actually used is what gets stored.
    """
    first = (user.full_name or "").strip().split(" ")[0]
    cleaned = "".join(ch for ch in first.lower() if ch.isalpha()) or "candidate"
    return f"{cleaned}@jobquick.site"
