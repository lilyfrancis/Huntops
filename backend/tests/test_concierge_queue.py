"""Working the queue: claiming a row, filing it, and saying so.

The queue had the right buttons in the wrong place, no way to see that a
colleague was already filling the same form, and nothing at all went to the
user once their application was filed — so from the outside, asking us to
apply was indistinguishable from nothing happening.
"""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.models.application import Application
from app.models.enums import (
    ConciergeStatus,
    ExperienceLevel,
    FilingChannel,
    JobStatus,
    JobType,
    UserRole,
)
from app.models.job import Job
from app.models.user import User
from app.services import concierge
from tests.conftest import auth_headers, register_user


def _admin(client, email) -> dict:
    register_user(client, email=email)
    from app.db.base import SessionLocal

    session = SessionLocal()
    session.query(User).filter(User.email == email).one().role = UserRole.admin
    session.commit()
    session.close()
    resp = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    return auth_headers(resp.json()["access_token"])


def _waiting(db, email="waiting@realmail.co") -> Application:
    seeker = User(
        email=email, full_name="Ada Waiting", password_hash="x",
        role=UserRole.job_seeker, is_approved=True,
    )
    job = Job(
        title="Head of Sales", company_name="Paystack", location="Lagos",
        description="d", source="import", source_url=f"https://x.test/{uuid.uuid4()}",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior,
    )
    db.add_all([seeker, job])
    db.flush()
    application = Application(
        job_id=job.id, candidate_id=seeker.id, candidate_name=seeker.full_name,
        candidate_email=seeker.email, is_concierge=True,
        concierge_status=ConciergeStatus.queued,
    )
    db.add(application)
    db.commit()
    return application


# ---------- claiming ----------

def test_a_second_person_cannot_take_a_claimed_row(client, db_session):
    """The entire point. Two agents filling the same form is the failure
    this exists to stop."""
    first = _admin(client, "agent-one@realmail.co")
    second = _admin(client, "agent-two@realmail.co")
    application = _waiting(db_session)

    mine = client.post(f"/api/admin/concierge/{application.id}/claim", headers=first)
    theirs = client.post(f"/api/admin/concierge/{application.id}/claim", headers=second)

    assert mine.status_code == 200
    assert theirs.status_code == 409


def test_claiming_your_own_row_again_is_not_an_error(client, db_session):
    """Coming back to a row you are already working on should push the clock
    out, not refuse you."""
    headers = _admin(client, "agent-again@realmail.co")
    application = _waiting(db_session, "again@realmail.co")

    client.post(f"/api/admin/concierge/{application.id}/claim", headers=headers)
    second = client.post(f"/api/admin/concierge/{application.id}/claim", headers=headers)

    assert second.status_code == 200


def test_a_claim_lapses_so_a_row_is_not_locked_for_the_day(client, db_session):
    """Somebody closes their laptop mid-form. Without expiry the queue looks
    worked and nothing moves."""
    first = _admin(client, "agent-gone@realmail.co")
    second = _admin(client, "agent-next@realmail.co")
    application = _waiting(db_session, "lapsed@realmail.co")

    client.post(f"/api/admin/concierge/{application.id}/claim", headers=first)
    application.claimed_at = datetime.now(timezone.utc) - concierge.CLAIM_HOLDS_FOR - timedelta(minutes=1)
    db_session.commit()

    assert client.post(f"/api/admin/concierge/{application.id}/claim", headers=second).status_code == 200


def test_the_queue_says_who_is_holding_a_row(client, db_session):
    """A name, so the person reading it moves to another row instead of
    opening the same job."""
    first = _admin(client, "agent-named@realmail.co")
    second = _admin(client, "agent-reader@realmail.co")
    application = _waiting(db_session, "held@realmail.co")
    client.post(f"/api/admin/concierge/{application.id}/claim", headers=first)

    rows = client.get("/api/admin/concierge", headers=second).json()
    row = [r for r in rows if r["id"] == str(application.id)][0]

    assert row["claimed_by"] is not None
    assert row["claimed_by_me"] is False


def test_your_own_claim_reads_as_yours(client, db_session):
    headers = _admin(client, "agent-self@realmail.co")
    application = _waiting(db_session, "self@realmail.co")
    client.post(f"/api/admin/concierge/{application.id}/claim", headers=headers)

    rows = client.get("/api/admin/concierge", headers=headers).json()
    row = [r for r in rows if r["id"] == str(application.id)][0]

    assert row["claimed_by_me"] is True


def test_releasing_puts_it_back(client, db_session):
    first = _admin(client, "agent-release@realmail.co")
    second = _admin(client, "agent-taker@realmail.co")
    application = _waiting(db_session, "released@realmail.co")

    client.post(f"/api/admin/concierge/{application.id}/claim", headers=first)
    client.post(f"/api/admin/concierge/{application.id}/release", headers=first)

    assert client.post(f"/api/admin/concierge/{application.id}/claim", headers=second).status_code == 200


def test_filing_it_frees_the_claim(client, db_session):
    """Otherwise a filed row stays 'in use' for half an hour."""
    headers = _admin(client, "agent-filer@realmail.co")
    application = _waiting(db_session, "freed@realmail.co")
    client.post(f"/api/admin/concierge/{application.id}/claim", headers=headers)

    client.patch(
        f"/api/admin/concierge/{application.id}", headers=headers,
        json={"concierge_status": "submitted"},
    )

    db_session.refresh(application)
    assert application.claimed_at is None


# ---------- how it was filed ----------

def test_the_channel_is_recorded(client, db_session):
    """The evidence for whether any of this is worth automating."""
    headers = _admin(client, "agent-channel@realmail.co")
    application = _waiting(db_session, "channel@realmail.co")

    client.patch(
        f"/api/admin/concierge/{application.id}", headers=headers,
        json={"concierge_status": "submitted", "filed_via": "email"},
    )

    db_session.refresh(application)
    assert application.filed_via is FilingChannel.email


def test_a_mark_without_a_channel_still_goes_through(client, db_session):
    """A queue that refuses finished work in order to collect a statistic
    stops being worked."""
    headers = _admin(client, "agent-nochannel@realmail.co")
    application = _waiting(db_session, "nochannel@realmail.co")

    resp = client.patch(
        f"/api/admin/concierge/{application.id}", headers=headers,
        json={"concierge_status": "submitted"},
    )

    assert resp.status_code == 200


# ---------- telling the user ----------

def test_filing_it_tells_the_user(client, db_session):
    headers = _admin(client, "agent-tells@realmail.co")
    application = _waiting(db_session, "told@realmail.co")

    with patch("app.services.notifications.send_email") as send:
        client.patch(
            f"/api/admin/concierge/{application.id}", headers=headers,
            json={"concierge_status": "submitted"},
        )

    assert send.called
    to, subject, body = send.call_args[0][:3]
    assert to == "told@realmail.co"
    assert "Head of Sales" in subject and "Paystack" in subject
    assert "has been filed" in body


def test_a_blocked_one_says_why_and_that_credits_are_safe(client, db_session):
    """Silence after a failure is worse than the failure."""
    headers = _admin(client, "agent-blocks@realmail.co")
    application = _waiting(db_session, "blocked-user@realmail.co")

    with patch("app.services.notifications.send_email") as send:
        client.patch(
            f"/api/admin/concierge/{application.id}", headers=headers,
            json={"concierge_status": "blocked", "note": "The listing was taken down"},
        )

    body = send.call_args[0][2]
    assert "The listing was taken down" in body
    assert "credits" in body


def test_nothing_is_sent_before_the_work_is_done(client, db_session):
    """The one that matters. An email saying an application has been filed,
    sent before it is filed, is a false statement to somebody who paid for
    the thing it describes — they may stop applying elsewhere on the
    strength of it. Only submitted and blocked ever notify."""
    headers = _admin(client, "agent-quiet@realmail.co")
    application = _waiting(db_session, "quiet@realmail.co")

    with patch("app.services.notifications.send_email") as send:
        client.patch(
            f"/api/admin/concierge/{application.id}", headers=headers,
            json={"concierge_status": "in_progress"},
        )

    assert not send.called


def test_a_dead_mail_server_does_not_lose_the_record_of_the_work(client, db_session):
    """The application was genuinely filed. Rolling that back because SMTP
    was down would send the agent to do it twice."""
    headers = _admin(client, "agent-smtp@realmail.co")
    application = _waiting(db_session, "smtp@realmail.co")

    with patch("app.services.notifications.send_email", side_effect=OSError("no smtp")):
        resp = client.patch(
            f"/api/admin/concierge/{application.id}", headers=headers,
            json={"concierge_status": "submitted"},
        )

    assert resp.status_code == 200
    db_session.refresh(application)
    assert application.concierge_status is ConciergeStatus.submitted
