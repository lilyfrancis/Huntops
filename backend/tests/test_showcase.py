"""The page ad traffic lands on.

The expensive failure here is not a bug: it is paying to bring somebody to a
job that no longer exists. Everything on the page is read live for that
reason, and these tests are mostly about what the page refuses to claim.
"""

import uuid

from app.models.enums import ExperienceLevel, JobStatus, JobType
from app.models.job import Job


def _job(db, title="Senior Engineer", company="Paystack", *, salary=None, **kw):
    fields = dict(
        title=title, company_name=company, location="Remote", description="d",
        source="import", source_url=f"https://x.test/{uuid.uuid4()}",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior, salary_annual_max=salary,
    )
    fields.update(kw)
    job = Job(**fields)
    db.add(job)
    db.commit()
    return job


# ---------- it must not advertise what is gone ----------

def test_a_taken_down_role_is_not_shown_as_available(client, db_session):
    """Paying to send somebody to a dead listing is the one failure that
    costs real money twice: the click, and the person."""
    gone = _job(db_session, "Content Creator", "HardLaunch", status=JobStatus.closed)

    body = client.get(f"/api/showcase?job={gone.id}").json()

    assert body["featured"] is None
    assert body["featured_expired"] is True


def test_a_missing_role_is_not_quietly_swapped_for_another(client, db_session):
    """Showing a different job under the advert's headline is a
    bait-and-switch, not a recovery."""
    _job(db_session, "Something Else")

    body = client.get(f"/api/showcase?job={uuid.uuid4()}").json()

    assert body["featured"] is None
    assert body["featured_expired"] is True


def test_a_live_role_is_featured(client, db_session):
    live = _job(db_session, "Media Buyer", "ZipTalents")

    body = client.get(f"/api/showcase?job={live.id}").json()

    assert body["featured"] is not None
    assert body["featured_expired"] is False


def test_no_job_asked_for_is_not_an_expired_one(client, db_session):
    """Somebody who arrives at the page directly has not been let down."""
    _job(db_session)

    assert client.get("/api/showcase").json()["featured_expired"] is False


# ---------- it must not give the product away ----------

def test_the_page_does_not_leak_company_or_apply_link(client, db_session):
    """Without this the landing page is a way to read the whole board
    without ever making an account."""
    _job(db_session, "Account Manager", "Forge HQ")

    row = client.get("/api/showcase").json()["jobs"][0]

    assert row["company_name"] is None
    assert row["source_url"] is None
    assert row["locked"] is True


def test_the_featured_role_is_redacted_too(client, db_session):
    live = _job(db_session, "Business Development Lead", "Humanity Protocol")

    featured = client.get(f"/api/showcase?job={live.id}").json()["featured"]

    assert featured["source_url"] is None
    assert featured["locked"] is True


# ---------- what it chooses to show ----------

def test_priced_roles_come_first(client, db_session):
    """Salary is the hook, and only about one listing in ten carries one.
    Without this ordering a page of nine shows none of them."""
    for i in range(6):
        _job(db_session, f"Unpriced {i}", f"Company {i}")
    _job(db_session, "Paid Well", "Clera", salary=90_000)

    titles = [j["title"] for j in client.get("/api/showcase").json()["jobs"]]

    assert "Paid Well" in titles[0]


def test_one_role_per_company(client, db_session):
    """Six listings from one employer reads as a scraped feed, not a
    market."""
    for i in range(5):
        _job(db_session, f"Role {i}", "Same Company")
    _job(db_session, "Another", "Different Company")

    rows = client.get("/api/showcase").json()["jobs"]

    assert len(rows) == 2


def test_closed_roles_never_appear(client, db_session):
    _job(db_session, "Open Role", "A")
    _job(db_session, "Shut Role", "B", status=JobStatus.closed)

    titles = " ".join(j["title"] for j in client.get("/api/showcase").json()["jobs"])

    assert "Shut" not in titles


# ---------- the numbers on it ----------

def test_the_counts_are_read_from_the_table(client, db_session):
    """A hardcoded "28,000 jobs" is wrong the day after it is written, and
    wrong in the direction that makes the page a lie."""
    _job(db_session, "One", "A", salary=50_000)
    _job(db_session, "Two", "B")
    _job(db_session, "Gone", "C", status=JobStatus.closed)

    counts = client.get("/api/showcase").json()["counts"]

    assert counts["open_jobs"] == 2
    assert counts["with_salary"] == 1


def test_the_application_claim_is_derived_from_the_plan(client, db_session):
    """"20 applications" has to keep meaning what Pro actually covers, or
    the page promises something a price change quietly withdraws."""
    from app.core.config import get_settings

    settings = get_settings()
    body = client.get("/api/showcase").json()

    assert body["applications_per_plan"] == (
        settings.PRO_TIER_CREDITS // settings.CONCIERGE_CREDIT_COST
    )
    assert body["free_reveals"] == settings.FREE_TIER_CREDITS // settings.UNLOCK_CREDIT_COST


def test_it_needs_no_login(client, db_session):
    """It is read before signing up or it does nothing at all."""
    _job(db_session)

    assert client.get("/api/showcase").status_code == 200


# ---------- the title, and only the title ----------

def test_titles_are_readable_on_the_landing_page(client, db_session):
    """The advert named the role in public. Bulleting it on the page the
    advert points at hides something the campaign itself published, and a
    page of half-dotted headlines reads as broken rather than as locked."""
    _job(db_session, "Senior User Acquisition Manager", "Clera")

    row = client.get("/api/showcase").json()["jobs"][0]

    assert row["title"] == "Senior User Acquisition Manager"


def test_the_signed_in_board_still_masks_titles(client, db_session):
    """The exemption is for the landing page alone. If it leaked into the
    board, three free reveals would stop being worth anything."""
    _job(db_session, "Senior User Acquisition Manager", "Clera")

    row = client.get("/api/jobs?limit=1").json()[0]

    assert row["title"] != "Senior User Acquisition Manager"
    assert row["company_name"] is None
