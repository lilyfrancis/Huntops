"""A free signup must not cost anything at the provider.

Before this, a free account cost exactly what a paying one did: a model read
of its CV on signup, forty job scores every time it opened Matches, and
forty more every morning in the digest — for as long as the account existed,
whether or not anybody ever paid. With no revenue yet, that is a bill that
grows with sign-ups and never with income, which is what emptied the
balance.

Free accounts are now scored locally: a real ranking from their own CV, no
provider call. Paying turns the model on, and it then reads exactly the rows
it has not read before.
"""

import io
import uuid
from unittest.mock import patch

import pytest

from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import ExperienceLevel, JobStatus, JobType, SubscriptionTier
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.resume import Resume
from app.models.user import User
from app.services import entitlements
from tests.conftest import register_user

CV = "Backend engineer, 7 years of Python, Django, PostgreSQL and REST APIs."


def _job(db, title="Backend Engineer") -> Job:
    job = Job(
        title=title, description="d" * 200, requirements=["Python", "Django"],
        location="Lagos, Nigeria", job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior, source="remotive",
        source_url=f"https://x.test/{uuid.uuid4()}", status=JobStatus.active,
    )
    db.add(job)
    db.commit()
    return job


def _user(db, **kw) -> User:
    user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x",
                full_name="Amara Obi", role="job_seeker", **kw)
    db.add(user)
    db.flush()
    return user


# ---------- who counts as paying ----------

def test_a_brand_new_account_has_not_paid(db_session):
    assert entitlements.has_paid(db_session, _user(db_session)) is False


def test_the_free_signup_bonus_is_not_a_payment(db_session):
    """It is a grant we make ourselves. Counting it would hand the model to
    every account on the system the moment they registered."""
    user = _user(db_session)
    db_session.add(CreditLedgerEntry(
        user_id=user.id, action=entitlements.SIGNUP_BONUS_ACTION, amount=10, balance_after=10,
    ))
    db_session.commit()

    assert entitlements.has_paid(db_session, user) is False


def test_a_subscription_counts(db_session):
    assert entitlements.has_paid(db_session, _user(db_session, subscription_tier=SubscriptionTier.pro))


def test_a_one_off_credit_pack_counts(db_session):
    """Somebody who buys credits without subscribing has paid, and the ledger
    is the only record that says so."""
    user = _user(db_session)
    db_session.add(CreditLedgerEntry(
        user_id=user.id, action="credit_pack_medium", amount=50, balance_after=50,
    ))
    db_session.commit()

    assert entitlements.has_paid(db_session, user) is True


def test_an_operator_account_is_never_degraded(db_session):
    assert entitlements.has_paid(db_session, _user(db_session, unlimited_credits=True)) is True


def test_opening_a_checkout_and_abandoning_it_is_not_paying(db_session):
    """paystack_customer_code is set when the payment page is opened, not
    when money arrives. Reading it as payment would hand out the model for
    free to anybody who clicked Upgrade and changed their mind."""
    user = _user(db_session, paystack_customer_code="CUS_abandoned")

    assert entitlements.has_paid(db_session, user) is False


# ---------- what that buys, and what it does not ----------

@pytest.fixture
def seeker(client):
    data = register_user(client, email=f"free-{uuid.uuid4()}@example.com")
    return {"Authorization": f"Bearer {data['access_token']}"}, uuid.UUID(data["user"]["id"])


def test_a_free_account_uploading_a_cv_makes_no_provider_call(client, seeker):
    headers, _ = seeker

    with patch("app.services.ai_client.complete_json", side_effect=AssertionError("paid for a free user")):
        resp = client.post(
            "/api/resumes/upload", headers=headers,
            files={"file": ("cv.txt", io.BytesIO(CV.encode() * 6), "text/plain")},
        )

    assert resp.status_code == 201, resp.text
    assert resp.json()["parse_status"] == "pending"


def test_a_free_account_still_gets_a_real_ranking(client, db_session, seeker):
    """Not a sample and not an empty page: scored from their own CV, with a
    reason naming the overlap it found."""
    from app.db.base import SessionLocal

    headers, user_id = seeker
    _job(db_session)
    session = SessionLocal()
    try:
        session.add(Resume(user_id=user_id, raw_text=CV * 6, label="CV", parse_status="pending"))
        session.commit()
    finally:
        session.close()

    with patch("app.services.ai_client.complete_json", side_effect=AssertionError("paid for a free user")):
        body = client.get("/api/ai/match-jobs", headers=headers).json()

    assert len(body["matches"]) == 1
    assert "python" in body["matches"][0]["reason"].lower()

    session = SessionLocal()
    try:
        assert session.query(JobMatch).filter(JobMatch.user_id == user_id).one().scored_by == "heuristic"
    finally:
        session.close()


def test_paying_turns_the_model_on(client, db_session, seeker):
    from app.db.base import SessionLocal
    from app.schemas.ai import JobFitScore

    headers, user_id = seeker
    _job(db_session)
    session = SessionLocal()
    try:
        session.add(Resume(user_id=user_id, raw_text=CV * 6, label="CV",
                           parsed_skills=["Python"], experience_years=7))
        session.get(User, user_id).subscription_tier = SubscriptionTier.pro
        session.commit()
    finally:
        session.close()

    with patch("app.services.matching.score_jobs") as scored:
        scored.side_effect = lambda resume, jobs, market: [
            (j, JobFitScore(job_index=i, overall_score=91, skills_score=91,
                            experience_score=91, location_score=91, reason="model"), False)
            for i, j in enumerate(jobs)
        ]
        body = client.get("/api/ai/match-jobs", headers=headers).json()

    assert body["matches"][0]["fit_score"] == 91
    session = SessionLocal()
    try:
        assert session.query(JobMatch).filter(JobMatch.user_id == user_id).one().scored_by == "ai"
    finally:
        session.close()
