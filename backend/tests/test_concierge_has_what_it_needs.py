"""What the person filing an application is actually given.

The queue handed over a job link and nothing else. Somebody was being asked
to apply on another person's behalf without the CV — the document the
application is made of — and, unless that person had separately paid to
tailor one, without a cover letter either. Fifteen credits bought a form
filled from nothing.
"""

import io
import uuid
from unittest.mock import patch

from app.models.application import Application
from app.models.application_draft import ApplicationDraft
from app.models.enums import (
    ConciergeStatus,
    ExperienceLevel,
    JobStatus,
    JobType,
    SubscriptionTier,
    UserRole,
)
from app.models.job import Job
from app.models.resume import Resume
from app.models.user import User
from tests.conftest import auth_headers, register_user


def _admin(client, email="cv-admin@realmail.co"):
    register_user(client, email=email)
    from app.db.base import SessionLocal

    session = SessionLocal()
    session.query(User).filter(User.email == email).one().role = UserRole.admin
    session.commit()
    session.close()
    resp = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    return auth_headers(resp.json()["access_token"])


def _queued(db, email="seeker-cv@realmail.co", *, with_file=True):
    seeker = User(
        email=email, full_name="Ada Seeker", password_hash="x",
        role=UserRole.job_seeker, is_approved=True,
        subscription_tier=SubscriptionTier.pro, ai_credits=300,
    )
    job = Job(
        title="Media Buyer", company_name="ZipTalents", location="Remote",
        description="d", source="import", source_url=f"https://x.test/{uuid.uuid4()}",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior,
    )
    db.add_all([seeker, job])
    db.flush()
    db.add(Resume(
        user_id=seeker.id, label="My CV", raw_text="Ten years of media buying.",
        is_primary=True, file_name="ada-cv.pdf",
        file_bytes=b"%PDF-1.4 fake" if with_file else None,
        content_type="application/pdf" if with_file else None,
    ))
    application = Application(
        job_id=job.id, candidate_id=seeker.id, candidate_name=seeker.full_name,
        candidate_email=seeker.email, is_concierge=True,
        concierge_status=ConciergeStatus.queued,
    )
    db.add(application)
    db.commit()
    return application, seeker, job


# ---------- the CV ----------

def test_the_queue_hands_over_the_cv(client, db_session):
    headers = _admin(client)
    application, _, _ = _queued(db_session)

    row = [
        r for r in client.get("/api/admin/concierge", headers=headers).json()
        if r["id"] == str(application.id)
    ][0]

    assert row["cv_file_name"] == "ada-cv.pdf"
    assert row["has_cv_file"] is True
    assert "media buying" in row["cv_text"]


def test_the_cv_file_can_be_downloaded(client, db_session):
    headers = _admin(client, "cv-admin-2@realmail.co")
    application, _, _ = _queued(db_session, "seeker-dl@realmail.co")

    resp = client.get(f"/api/admin/concierge/{application.id}/cv", headers=headers)

    assert resp.status_code == 200
    assert resp.content == b"%PDF-1.4 fake"
    assert "ada-cv.pdf" in resp.headers["content-disposition"]


def test_the_cv_downloads_rather_than_opening_in_a_tab(client, db_session):
    """Somebody else's CV rendered in a browser tab is one stray
    screen-share away from being a problem."""
    headers = _admin(client, "cv-admin-3@realmail.co")
    application, _, _ = _queued(db_session, "seeker-inline@realmail.co")

    resp = client.get(f"/api/admin/concierge/{application.id}/cv", headers=headers)

    assert resp.headers["content-disposition"].startswith("attachment")


def test_a_candidate_who_uploaded_before_this_is_said_so_plainly(client, db_session):
    """Rather than a blank button that does nothing when clicked."""
    headers = _admin(client, "cv-admin-4@realmail.co")
    application, _, _ = _queued(db_session, "seeker-nofile@realmail.co", with_file=False)

    resp = client.get(f"/api/admin/concierge/{application.id}/cv", headers=headers)

    assert resp.status_code == 404
    assert "before we kept the document" in resp.json()["detail"]


def test_only_an_admin_can_fetch_a_cv(client, db_session):
    application, _, _ = _queued(db_session, "seeker-private@realmail.co")
    nosy = register_user(client, email="nosy@realmail.co")

    anon = client.get(f"/api/admin/concierge/{application.id}/cv")
    theirs = client.get(
        f"/api/admin/concierge/{application.id}/cv",
        headers=auth_headers(nosy["access_token"]),
    )

    assert anon.status_code in (401, 403)
    assert theirs.status_code in (401, 403)


# ---------- the letter ----------

def test_asking_us_to_apply_writes_the_letter(client, db_session):
    """Fifteen credits bought a form filled from a raw CV unless they had
    separately spent ten more. Most will not have."""
    from app.services import concierge

    _, seeker, job = _queued(db_session, "wants-letter@realmail.co")
    db_session.query(Application).delete()
    db_session.commit()

    with patch("app.services.tailoring.generate") as generate:
        generate.return_value = ApplicationDraft(
            user_id=seeker.id, job_id=job.id,
            cover_letter="Dear ZipTalents,", bullets=["Bought media"],
        )
        application = concierge.request(db_session, seeker, job)

    assert generate.called
    assert generate.call_args.kwargs["charge"] is False
    assert application.cover_letter == "Dear ZipTalents,"


def test_it_is_not_charged_for_twice(client, db_session):
    """The fifteen credits are for filing the application, and the letter is
    part of what that buys."""
    from app.services import concierge

    _, seeker, job = _queued(db_session, "charged-once@realmail.co")
    db_session.query(Application).delete()
    db_session.commit()
    before = seeker.ai_credits

    with patch("app.services.tailoring.generate") as generate:
        generate.return_value = ApplicationDraft(
            user_id=seeker.id, job_id=job.id, cover_letter="x", bullets=[]
        )
        concierge.request(db_session, seeker, job)

    db_session.refresh(seeker)
    from app.core.config import get_settings

    assert before - seeker.ai_credits == get_settings().CONCIERGE_CREDIT_COST


def test_a_dead_model_does_not_swallow_a_paid_request(client, db_session):
    """The application still queues and whoever files it writes the letter.
    Losing somebody's paid request because an API was down is the worst
    possible way to handle an API being down."""
    from app.services import concierge

    _, seeker, job = _queued(db_session, "model-down@realmail.co")
    db_session.query(Application).delete()
    db_session.commit()

    with patch("app.services.tailoring.generate", side_effect=RuntimeError("no credit")):
        application = concierge.request(db_session, seeker, job)

    assert application.concierge_status is ConciergeStatus.queued
    assert application.cover_letter is None


def test_an_existing_letter_is_not_rewritten(client, db_session):
    """They already paid ten credits for it, and may have edited it."""
    from app.services import concierge

    _, seeker, job = _queued(db_session, "already-written@realmail.co")
    db_session.query(Application).delete()
    db_session.add(ApplicationDraft(
        user_id=seeker.id, job_id=job.id,
        cover_letter="The one I edited myself", bullets=[],
    ))
    db_session.commit()

    with patch("app.services.tailoring.generate") as generate:
        application = concierge.request(db_session, seeker, job)

    assert not generate.called
    assert application.cover_letter == "The one I edited myself"
