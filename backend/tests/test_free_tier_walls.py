"""What fifteen free credits buy, and what they do not.

Three things cost credits. One of them — unlocking a listing — costs us
nothing to serve: it reveals a company name and a link already in the
database. The other two have real cost behind them, and giving them away
removes the reason to pay for them: a tailored cover letter is a model
call, and a concierge application is a person filing a form by hand, which
does not get cheaper at advertising scale.

So free credits buy unlocks. Three real companies somebody can go after
today, for anyone who signs up, however many that is.
"""

import uuid

import pytest

from app.models.enums import ExperienceLevel, JobStatus, JobType, SubscriptionTier
from app.models.job import Job
from app.models.user import User
from app.services import entitlements
from tests.conftest import register_user


def _job(db, source="remotive") -> Job:
    job = Job(
        title="Head of Sales", description="d" * 200, requirements=["Sales"],
        location="Lagos, Nigeria", job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior, source=source,
        source_url=f"https://x.test/{uuid.uuid4()}", status=JobStatus.active,
        company_name="Paystack",
    )
    db.add(job)
    db.commit()
    return job


def _seeker(client, email, credits=15):
    from app.db.base import SessionLocal

    data = register_user(client, email=email)
    session = SessionLocal()
    try:
        session.get(User, uuid.UUID(data["user"]["id"])).ai_credits = credits
        session.commit()
    finally:
        session.close()
    return {"Authorization": f"Bearer {data['access_token']}"}, uuid.UUID(data["user"]["id"])


def _make_paying(user_id):
    from app.db.base import SessionLocal

    session = SessionLocal()
    try:
        session.get(User, user_id).subscription_tier = SubscriptionTier.pro
        session.commit()
    finally:
        session.close()


# ---------- what free credits still buy ----------

def test_a_free_account_can_still_unlock_listings(client, db_session):
    """The thing worth giving away: it costs nothing to serve and it is the
    moment the product proves itself."""
    job = _job(db_session)
    headers, _ = _seeker(client, f"unlock-{uuid.uuid4()}@example.com")

    resp = client.post(f"/api/jobs/{job.id}/unlock", headers=headers)

    assert resp.status_code == 200, resp.text
    assert resp.json()["company_name"] == "Paystack"


def test_fifteen_credits_is_three_unlocks(client, db_session):
    headers, _ = _seeker(client, f"three-{uuid.uuid4()}@example.com")

    for _ in range(3):
        job = _job(db_session)
        assert client.post(f"/api/jobs/{job.id}/unlock", headers=headers).status_code == 200

    fourth = _job(db_session)
    assert client.post(f"/api/jobs/{fourth.id}/unlock", headers=headers).status_code == 402


# ---------- and what they do not ----------

def test_a_free_account_cannot_buy_a_cover_letter(client, db_session):
    """A model call. Ten of the fifteen free credits would have bought one,
    which is one paid-for Sonnet call per signup at advertising scale."""
    job = _job(db_session)
    headers, _ = _seeker(client, f"tailor-{uuid.uuid4()}@example.com")

    resp = client.post(f"/api/applications/draft/{job.id}", headers=headers)

    assert resp.status_code == 402
    # The wall is the pitch: a refusal that does not say what paying buys is
    # a dead end.
    assert "paid plan" in resp.json()["detail"]
    assert "unlock" in resp.json()["detail"]


def test_a_paying_account_can(client, db_session, monkeypatch):
    from app.schemas.ai import TailoredApplication
    from app.services import tailoring

    job = _job(db_session, source="internal")
    headers, user_id = _seeker(client, f"paid-tailor-{uuid.uuid4()}@example.com", credits=100)
    _make_paying(user_id)

    from app.db.base import SessionLocal
    from app.models.resume import Resume

    session = SessionLocal()
    try:
        session.add(Resume(user_id=user_id, raw_text="x" * 200, label="CV",
                           parsed_skills=["Sales"], experience_years=6))
        session.commit()
    finally:
        session.close()

    monkeypatch.setattr(
        tailoring.ai_client, "complete_json",
        lambda **kw: TailoredApplication(cover_letter="Dear team", bullets=["a"]).model_dump(),
    )

    resp = client.post(f"/api/applications/draft/{job.id}", headers=headers)

    assert resp.status_code == 200, resp.text


def test_a_free_account_cannot_have_us_file_an_application(client, db_session):
    """Worse than the model call: a person doing it by hand, which does not
    get cheaper with volume."""
    job = _job(db_session)
    headers, _ = _seeker(client, f"concierge-{uuid.uuid4()}@example.com")

    resp = client.post("/api/applications", headers=headers, json={"job_id": str(job.id)})

    assert resp.status_code == 402, resp.text
    assert "paid plan" in resp.json()["detail"]


# ---------- the rule itself ----------

def test_the_refusal_says_what_paying_would_buy(db_session):
    user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x",
                full_name="Amara Obi", role="job_seeker")
    db_session.add(user)
    db_session.flush()

    with pytest.raises(entitlements.PaymentRequired) as e:
        entitlements.require_paid(db_session, user, "A tailored cover letter")

    assert "A tailored cover letter" in str(e.value)
    assert "unlock listings" in str(e.value)


def test_an_operator_account_is_never_walled(db_session):
    user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x",
                full_name="Lily", role="job_seeker", unlimited_credits=True)
    db_session.add(user)
    db_session.flush()

    entitlements.require_paid(db_session, user, "Anything")  # does not raise


# ---------- telling them a better reading exists ----------

def test_a_free_run_says_its_scores_came_from_keywords(client, db_session):
    """Both scorers render the same way — a number and a sentence — so
    without this a free user has no way to know a fuller reading exists."""
    from app.db.base import SessionLocal
    from app.models.resume import Resume

    _job(db_session)
    headers, user_id = _seeker(client, f"local-{uuid.uuid4()}@example.com")
    session = SessionLocal()
    try:
        session.add(Resume(user_id=user_id, raw_text="Sales leader, 8 years." * 10,
                           label="CV", parse_status="pending"))
        session.commit()
    finally:
        session.close()

    body = client.get("/api/ai/match-jobs", headers=headers).json()

    assert body["scored_locally"] is True
