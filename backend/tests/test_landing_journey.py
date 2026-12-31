"""The separate journey for people who arrived from the remote-jobs page.

Two groups, and the second one matters more: a visitor who came any other
way must see exactly what they saw before this existed. A landing
experiment that quietly changes the ordinary journey is an experiment with
no control group.
"""

import uuid

from app.models.enums import (
    ExperienceLevel,
    JobStatus,
    JobType,
    SubscriptionTier,
    UserRole,
)
from app.models.job import Job
from app.models.user import User
from app.services import landing_journey
from tests.conftest import auth_headers, register_user


def _job(db, slug, title="Media Buyer", *, active=True, salary=90_000):
    job = Job(
        title=title, company_name="ZipTalents", location="Remote",
        description="Buy media.", source="import",
        source_url=f"https://x.test/{uuid.uuid4()}", slug=slug,
        salary_annual_max=salary,
        status=JobStatus.active if active else JobStatus.closed,
        job_type=JobType.full_time, experience_level=ExperienceLevel.mid,
    )
    db.add(job)
    db.commit()
    return job


def _admin(client, email):
    register_user(client, email=email)
    from app.db.base import SessionLocal

    s = SessionLocal()
    s.query(User).filter(User.email == email).one().role = UserRole.admin
    s.commit()
    s.close()
    token = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    return auth_headers(token.json()["access_token"])


# ---------- reading what they ticked ----------

def test_the_ticked_jobs_come_back_in_the_order_they_were_picked(client, db_session):
    """The page puts the job the advert was about first, and that is the
    one the visitor came for."""
    _job(db_session, "media-buyer", "Media Buyer")
    _job(db_session, "content-creator", "Content Creator")

    body = client.get("/api/landing/jobs?slugs=content-creator,media-buyer").json()

    assert [j["title"] for j in body["picked"]] == ["Content Creator", "Media Buyer"]


def test_a_slug_matching_nothing_is_named_not_fatal(client, db_session):
    """An advert outlives the listing it points at. Someone arriving the
    week after a role closed should see the others."""
    _job(db_session, "media-buyer")

    body = client.get("/api/landing/jobs?slugs=media-buyer,gone-last-week").json()

    assert [j["title"] for j in body["picked"]] == ["Media Buyer"]
    assert body["unknown"] == ["gone-last-week"]


def test_a_closed_job_is_not_offered(client, db_session):
    _job(db_session, "closed-role", active=False)

    body = client.get("/api/landing/jobs?slugs=closed-role").json()

    assert body["picked"] == []
    assert body["unknown"] == ["closed-role"]


def test_the_shelf_is_only_advertised_jobs(client, db_session):
    """Not the general feed. Showing somebody their matches before they
    have told us anything to match on is showing them noise."""
    _job(db_session, "media-buyer")
    db_session.add(Job(
        title="Not advertised", company_name="Elsewhere", location="Remote",
        description="d", source="remotive", source_url="https://y.test/1",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.mid,
    ))
    db_session.commit()

    body = client.get("/api/landing/jobs?slugs=media-buyer").json()

    assert all(j["title"] != "Not advertised" for j in body["others"])


def test_a_picked_job_is_not_repeated_in_the_shelf(client, db_session):
    _job(db_session, "media-buyer")
    _job(db_session, "content-creator", "Content Creator")

    body = client.get("/api/landing/jobs?slugs=media-buyer").json()

    assert all(j["title"] != "Media Buyer" for j in body["others"])


def test_signed_out_visitors_can_read_it(client, db_session):
    """The signup page shows what they picked before asking for an account."""
    _job(db_session, "media-buyer")

    assert client.get("/api/landing/jobs?slugs=media-buyer").status_code == 200


def test_the_company_is_still_hidden_from_a_stranger(client, db_session):
    """This journey changes what somebody is shown, never what they are
    allowed. A landing page is not a way round the lock."""
    _job(db_session, "media-buyer")

    picked = client.get("/api/landing/jobs?slugs=media-buyer").json()["picked"][0]

    assert picked["company_name"] is None
    assert picked["source_url"] is None
    assert picked["locked"] is True
    assert picked["title"] == "Media Buyer"  # the title is the draw


def test_a_crafted_url_cannot_ask_for_the_whole_board(client, db_session):
    """Someone who ticks every job on the page is near the cap; far above
    it is a crafted URL, not a person."""
    assert len(landing_journey.parse_slugs(",".join(f"job-{i}" for i in range(200)))) == 30


def test_duplicate_slugs_are_collapsed():
    assert landing_journey.parse_slugs("a,b,a, b ,") == ["a", "b"]


# ---------- the admin who names a job ----------

def test_an_admin_points_an_advertised_name_at_a_job(client, db_session):
    headers = _admin(client, "slug-admin@realmail.co")
    job = _job(db_session, None, "Head of Sales")

    resp = client.put(f"/api/admin/jobs/{job.id}/slug", json={"slug": "head-of-sales"}, headers=headers)

    assert resp.status_code == 200
    db_session.refresh(job)
    assert job.slug == "head-of-sales"


def test_one_advertised_name_points_at_one_job(client, db_session):
    headers = _admin(client, "slug-admin-2@realmail.co")
    _job(db_session, "media-buyer")
    other = _job(db_session, None, "Another role")

    resp = client.put(f"/api/admin/jobs/{other.id}/slug", json={"slug": "media-buyer"}, headers=headers)

    assert resp.status_code == 409
    assert "already points at" in resp.json()["detail"]


def test_a_slug_must_look_like_one(client, db_session):
    headers = _admin(client, "slug-admin-3@realmail.co")
    job = _job(db_session, None)

    resp = client.put(f"/api/admin/jobs/{job.id}/slug", json={"slug": "Media Buyer!"}, headers=headers)

    assert resp.status_code == 400


def test_a_slug_can_be_taken_away(client, db_session):
    headers = _admin(client, "slug-admin-4@realmail.co")
    job = _job(db_session, "media-buyer")

    client.put(f"/api/admin/jobs/{job.id}/slug", json={"slug": None}, headers=headers)

    db_session.refresh(job)
    assert job.slug is None


def test_only_an_admin_can_name_a_job(client, db_session):
    job = _job(db_session, None)
    ordinary = register_user(client, email="not-admin@realmail.co")

    resp = client.put(
        f"/api/admin/jobs/{job.id}/slug", json={"slug": "mine"},
        headers=auth_headers(ordinary["access_token"]),
    )

    assert resp.status_code in (401, 403)


# ---------- applying to several at once ----------

def _paid_seeker(client, db_session, email, credits=300):
    register_user(client, email=email)
    from app.db.base import SessionLocal

    s = SessionLocal()
    user = s.query(User).filter(User.email == email).one()
    user.subscription_tier = SubscriptionTier.pro
    user.ai_credits = credits
    s.commit()
    s.close()
    token = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    return auth_headers(token.json()["access_token"])


def test_applying_to_several_jobs_files_one_application_each(client, db_session):
    headers = _paid_seeker(client, db_session, "batch@realmail.co")
    a = _job(db_session, "media-buyer")
    b = _job(db_session, "content-creator", "Content Creator")

    body = client.post(
        "/api/landing/apply-all",
        json={"job_ids": [str(a.id), str(b.id)]}, headers=headers,
    ).json()

    assert body["filed"] == 2
    assert all(r["ok"] for r in body["results"])


def test_the_same_job_twice_is_charged_once(client, db_session):
    """Applying to several jobs must never charge twice for the same job."""
    headers = _paid_seeker(client, db_session, "no-double@realmail.co")
    job = _job(db_session, "media-buyer")

    body = client.post(
        "/api/landing/apply-all",
        json={"job_ids": [str(job.id), str(job.id)]}, headers=headers,
    ).json()

    assert body["filed"] == 1
    assert "already applied" in body["results"][1]["reason"].lower()


def test_running_out_partway_keeps_what_was_paid_for(client, db_session):
    """Rolling those back would take work the user asked for and paid for
    and undo it because a later job failed."""
    from app.core.config import get_settings

    cost = get_settings().CONCIERGE_CREDIT_COST
    headers = _paid_seeker(client, db_session, "runs-out@realmail.co", credits=cost)
    a = _job(db_session, "media-buyer")
    b = _job(db_session, "content-creator", "Content Creator")

    body = client.post(
        "/api/landing/apply-all",
        json={"job_ids": [str(a.id), str(b.id)]}, headers=headers,
    ).json()

    assert body["filed"] == 1
    assert body["results"][0]["ok"] is True
    assert body["results"][1]["ok"] is False
    assert body["credits_left"] == 0


def test_a_free_account_is_told_what_paying_buys(client, db_session):
    """The server blocks this, deliberately: a concierge application is a
    person filing a form by hand. The screen must open the top-up window
    rather than pretend the button failed."""
    free = register_user(client, email="free-applies@realmail.co")
    job = _job(db_session, "media-buyer")

    body = client.post(
        "/api/landing/apply-all",
        json={"job_ids": [str(job.id)]},
        headers=auth_headers(free["access_token"]),
    ).json()

    assert body["filed"] == 0
    assert "plan" in body["results"][0]["reason"].lower()


def test_a_job_that_has_gone_is_reported_not_fatal(client, db_session):
    headers = _paid_seeker(client, db_session, "gone-job@realmail.co")
    real = _job(db_session, "media-buyer")

    body = client.post(
        "/api/landing/apply-all",
        json={"job_ids": [str(uuid.uuid4()), str(real.id)]}, headers=headers,
    ).json()

    assert body["filed"] == 1
    assert "no longer listed" in body["results"][0]["reason"]


def test_applying_needs_a_login(client, db_session):
    job = _job(db_session, "media-buyer")

    resp = client.post("/api/landing/apply-all", json={"job_ids": [str(job.id)]})

    assert resp.status_code in (401, 403)


# ---------- the visitor who did not come from the landing page ----------

def test_the_ordinary_signup_is_unchanged(client, db_session):
    """Everyone else must see exactly what they see today."""
    before = client.get("/openapi.json").json()["paths"]["/api/auth/register"]

    _job(db_session, "media-buyer")
    client.get("/api/landing/jobs?slugs=media-buyer")

    assert client.get("/openapi.json").json()["paths"]["/api/auth/register"] == before


def test_the_ordinary_feed_does_not_gain_landing_jobs(client, db_session):
    """A slug is a label for the landing page, not a change to the board."""
    seeker = register_user(client, email="ordinary@realmail.co")
    _job(db_session, "media-buyer")

    body = client.get("/api/jobs?limit=10", headers=auth_headers(seeker["access_token"])).json()
    rows = body if isinstance(body, list) else body.get("items", [])

    assert all("slug" not in r or r.get("locked") is True for r in rows)


def test_an_ordinary_job_page_is_unchanged(client, db_session):
    """Jobs without a slug must behave as they do now."""
    seeker = register_user(client, email="ordinary-2@realmail.co")
    plain = Job(
        title="Plain role", company_name="Elsewhere", location="Remote",
        description="d", source="remotive", source_url="https://y.test/2",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.mid,
    )
    db_session.add(plain)
    db_session.commit()

    resp = client.get(f"/api/jobs/{plain.id}", headers=auth_headers(seeker["access_token"]))

    assert resp.status_code == 200
    assert resp.json()["locked"] is True
    assert resp.json()["company_name"] is None


# ---------- importing a job with the name its advert uses ----------

def test_a_csv_can_carry_the_advertised_name(client, db_session):
    """An advert and its listing arriving in one file is one chance to get
    them matched, not two."""
    from app.services import job_import

    rows = job_import.parse_csv(
        b"title,company,url,slug\n"
        b"Content Creator,HardLaunch,https://himalayas.app/c/1,content-creator\n"
    )
    result = job_import.import_rows(db_session, rows)

    assert result["created"] == 1
    assert db_session.query(Job).filter(Job.slug == "content-creator").one().title == "Content Creator"


def test_an_import_cannot_steal_a_name_already_in_use(client, db_session):
    from app.services import job_import

    _job(db_session, "content-creator", "The one already here")
    rows = job_import.parse_csv(
        b"title,company,url,slug\n"
        b"Content Creator,HardLaunch,https://himalayas.app/c/2,content-creator\n"
    )
    result = job_import.import_rows(db_session, rows)

    assert result["created"] == 0
    assert "already points at another job" in result["rejected_rows"][0]["reason"]


def test_a_malformed_slug_is_rejected_with_its_row(client, db_session):
    from app.services import job_import

    rows = job_import.parse_csv(
        b"title,company,url,slug\n"
        b"Content Creator,HardLaunch,https://himalayas.app/c/3,Content Creator!\n"
    )
    result = job_import.import_rows(db_session, rows)

    assert result["created"] == 0
    assert result["rejected_rows"][0]["row"] == 2


def test_an_import_without_a_slug_still_works(client, db_session):
    """Jobs without one must behave exactly as they do now."""
    from app.services import job_import

    rows = job_import.parse_csv(b"title,company,url\nPlain,Elsewhere,https://y.test/9\n")
    result = job_import.import_rows(db_session, rows)

    assert result["created"] == 1
    assert db_session.query(Job).filter(Job.title == "Plain").one().slug is None


# ---------- the page and the database must agree ----------

def test_every_advertised_job_has_a_listing_to_point_at():
    """A job on the landing page with no listing behind it takes 5 credits
    to reveal a company we do not hold, and queues an application with no
    address for whoever files it. Three were dropped from the page for
    exactly that reason; this is what stops them creeping back.
    """
    import csv
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    page = (root / "frontend/public/remote-jobs.html").read_text()
    block = re.search(r"var JOBS = \[(.*?)\n\];", page, re.S)
    assert block, "the landing page's JOBS list moved or was renamed"
    advertised = set(re.findall(r"\{id:'([a-z0-9-]+)'", block.group(1)))

    with (root / "backend/data/landing-jobs.csv").open() as f:
        importable = {row["slug"] for row in csv.DictReader(f)}

    missing = advertised - importable
    assert not missing, (
        f"These are advertised with no listing to import: {', '.join(sorted(missing))}. "
        f"Add them to landing-jobs.csv, or take them off the page."
    )
