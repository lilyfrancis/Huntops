"""What a free account can actually complete, end to end.

The free journey used to stop halfway: fifteen credits, three unlocks, and
then no way to say the application happened. The user went to the employer,
applied, and the product never heard about it — an empty Applications page,
zero stats, and nothing for an ad campaign to count as a conversion.

Filing on someone's behalf stays paid. That one is a person doing work by
hand, which does not get cheaper with volume and is the worst thing to give
away while buying traffic.
"""

import uuid

from app.core.config import get_settings
from app.models.job import Job
from app.models.enums import ExperienceLevel, JobStatus, JobType
from app.models.user import User
from app.services import unlocking
from tests.conftest import auth_headers, register_user

settings = get_settings()


def _job(db) -> Job:
    job = Job(
        title="Senior Backend Engineer", description="Paystack is hiring.",
        requirements=[], location="Lagos, Nigeria", job_type=JobType.full_time,
        experience_level=ExperienceLevel.mid, source="remotive",
        source_url=f"https://remotive.com/{uuid.uuid4()}",
        company_name="Paystack", status=JobStatus.active,
    )
    db.add(job)
    db.commit()
    return job


def _seeker(client, db, email):
    data = register_user(client, email=email)
    user = db.query(User).filter(User.email == email).one()
    return auth_headers(data["access_token"]), user


def test_a_free_account_can_unlock_and_then_record_its_own_application(client, db_session):
    job = _job(db_session)
    headers, user = _seeker(client, db_session, "free@example.com")

    assert client.post(f"/api/jobs/{job.id}/unlock", headers=headers).status_code == 200
    resp = client.post("/api/applications", headers=headers,
                       json={"job_id": str(job.id), "is_concierge": False})

    assert resp.status_code == 201
    assert resp.json()["is_concierge"] is False
    assert len(client.get("/api/applications/mine", headers=headers).json()) == 1


def test_recording_it_costs_nothing(client, db_session):
    """Nothing happens on our side: no model call, nobody filing a form."""
    job = _job(db_session)
    headers, user = _seeker(client, db_session, "thrifty@example.com")
    client.post(f"/api/jobs/{job.id}/unlock", headers=headers)
    db_session.refresh(user)
    before = user.ai_credits

    client.post("/api/applications", headers=headers,
                json={"job_id": str(job.id), "is_concierge": False})

    db_session.refresh(user)
    assert user.ai_credits == before


def test_it_cannot_be_used_as_a_free_unlock(client, db_session):
    """An application counts as an unlock everywhere else, so a note anyone
    could file on any listing would hand out the company and the link for
    nothing."""
    job = _job(db_session)
    headers, _ = _seeker(client, db_session, "crafty@example.com")

    resp = client.post("/api/applications", headers=headers,
                       json={"job_id": str(job.id), "is_concierge": False})

    assert resp.status_code == 402
    row = client.get("/api/jobs", headers=headers).json()[0]
    assert row["locked"] is True
    assert row["company_name"] is None


def test_filing_it_for_them_is_still_paid(client, db_session):
    job = _job(db_session)
    headers, _ = _seeker(client, db_session, "wants-service@example.com")
    client.post(f"/api/jobs/{job.id}/unlock", headers=headers)

    resp = client.post("/api/applications", headers=headers,
                       json={"job_id": str(job.id)})

    assert resp.status_code == 402
    assert "paid plan" in resp.json()["detail"]


def test_a_client_that_does_not_know_the_field_still_gets_the_paid_behaviour(client, db_session):
    """The default has to stay what this endpoint did before the field
    existed, or an old client's paid apply quietly becomes a note."""
    job = _job(db_session)
    headers, _ = _seeker(client, db_session, "old-client@example.com")
    client.post(f"/api/jobs/{job.id}/unlock", headers=headers)

    resp = client.post("/api/applications", headers=headers,
                       json={"job_id": str(job.id), "tailored_bullets": []})

    assert resp.status_code == 402


def test_the_same_job_cannot_be_recorded_twice(client, db_session):
    job = _job(db_session)
    headers, user = _seeker(client, db_session, "twice@example.com")
    unlocking.unlock(db_session, user, job)
    db_session.commit()
    body = {"job_id": str(job.id), "is_concierge": False}

    assert client.post("/api/applications", headers=headers, json=body).status_code == 201
    assert client.post("/api/applications", headers=headers, json=body).status_code == 400


def test_there_is_an_entry_pack_someone_might_actually_buy_first(client):
    """The smallest pack was a bigger cheque than a month of Pro, which is a
    strange thing to ask of someone the product has not yet paid. It has to
    be a real rung below the next one, not a rounding."""
    packs = sorted(client.get("/api/billing/credit-packs").json(), key=lambda p: p["price"])

    entry, second = packs[0], packs[1]

    assert entry["price"] * 2 <= second["price"]
    assert entry["credits"] >= settings.UNLOCK_CREDIT_COST * 3


def test_buying_more_is_never_worse_per_credit(client):
    packs = sorted(client.get("/api/billing/credit-packs").json(), key=lambda p: p["credits"])

    rates = [p["price"] / p["credits"] for p in packs]

    assert rates == sorted(rates, reverse=True), rates


def test_a_plan_still_beats_every_pack(client):
    """The entry pack must not undercut the thing it is meant to lead to."""
    from app.services.integration_checks import check_pricing_ladder

    assert check_pricing_ladder().ok is True


def test_two_currencies_in_one_ladder_is_caught(monkeypatch):
    """The defaults held Naira pack prices next to dollar plan prices, and
    the check reported that plans led — by three hundred times. Leading by
    that much is the symptom, not the success."""
    from app.services import integration_checks

    settings_obj = get_settings()
    monkeypatch.setattr(settings_obj, "CREDIT_PACKS",
                        "taste:20:2000,starter:100:8000", raising=False)
    monkeypatch.setattr(settings_obj, "PRO_PRICE", 24.0, raising=False)
    monkeypatch.setattr(settings_obj, "ELITE_PRICE", 89.0, raising=False)

    result = integration_checks.check_pricing_ladder()

    assert result.ok is False
    assert "Implausible gap" in result.detail
