"""The job list must redact what the detail route redacts.

The list endpoint took no viewer at all and returned rows as they came out
of the database, so a hundred unredacted listings — company, source and
apply URL — were one unauthenticated request away. Every other route
masked, which made the paywall look enforced while the cheapest way around
it was the first endpoint in the file.
"""

import uuid

from app.models.enums import ExperienceLevel, JobStatus, JobType
from app.models.job import Job
from app.models.user import User
from app.services import unlocking
from tests.conftest import auth_headers, register_user


def _external(db, **kw) -> Job:
    fields = dict(
        title="Senior Backend Engineer", description="Paystack is hiring.",
        requirements=[], location="Lagos, Nigeria", job_type=JobType.full_time,
        experience_level=ExperienceLevel.mid, source="remotive",
        source_url=f"https://remotive.com/{uuid.uuid4()}",
        company_name="Paystack", status=JobStatus.active,
    )
    job = Job(**{**fields, **kw})
    db.add(job)
    db.commit()
    return job


def test_a_stranger_cannot_read_the_company_off_the_list(client, db_session):
    _external(db_session)

    row = client.get("/api/jobs").json()[0]

    assert row["locked"] is True
    assert row["company_name"] is None
    assert row["source_url"] is None
    assert row["source"] == "hidden"
    assert "Paystack" not in row["title"]


def test_the_list_and_the_detail_route_agree(client, db_session):
    """They disagreed, and the one that leaked was the one that returns a
    hundred rows at a time."""
    job = _external(db_session)

    row = client.get("/api/jobs").json()[0]
    detail = client.get(f"/api/jobs/{job.id}").json()

    for field in ("locked", "company_name", "source_url", "source", "title"):
        assert row[field] == detail[field], field


def test_a_signed_in_user_who_has_not_unlocked_sees_no_more(client, db_session):
    _external(db_session)
    data = register_user(client, email="browsing@example.com")

    row = client.get("/api/jobs", headers=auth_headers(data["access_token"])).json()[0]

    assert row["locked"] is True
    assert row["company_name"] is None


def test_unlocking_shows_the_whole_listing_in_the_list_too(client, db_session):
    """The redaction has to lift where it should, or it is just a bug in the
    other direction."""
    job = _external(db_session)
    data = register_user(client, email="unlocker@example.com")
    headers = auth_headers(data["access_token"])
    user = db_session.query(User).filter(User.email == "unlocker@example.com").one()
    unlocking.unlock(db_session, user, job)
    db_session.commit()

    row = client.get("/api/jobs", headers=headers).json()[0]

    assert row["locked"] is False
    assert row["company_name"] == "Paystack"
    assert row["source_url"] is not None


def test_our_own_listings_are_never_masked(client, db_session):
    """Nothing to route around: the user applies through us either way."""
    _external(db_session, source="internal")

    row = client.get("/api/jobs").json()[0]

    assert row["locked"] is False
    assert row["company_name"] == "Paystack"


def test_the_whole_board_cannot_be_paged_out_unmasked(client, db_session):
    """The shape of the actual attack: one request, a hundred rows."""
    for _ in range(5):
        _external(db_session)

    rows = client.get("/api/jobs?limit=100").json()

    assert len(rows) == 5
    assert all(r["company_name"] is None for r in rows)
