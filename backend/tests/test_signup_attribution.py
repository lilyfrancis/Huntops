"""Which ad produced each signup, and which signups are not customers.

These are numbers an owner reads next to an ad invoice, so the two ways
they can be wrong both matter: a day boundary that is not the one they
mean, and their own test accounts counted as customers.
"""

import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.models.application import Application
from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import ApplicationStatus, ExperienceLevel, JobStatus, JobType, UserRole
from app.models.job import Job
from app.models.user import User
from app.services import growth
from tests.conftest import auth_headers, register_user

settings = get_settings()
LAGOS = ZoneInfo("Africa/Lagos")


def _admin_headers(client, email="growth-admin@example.com"):
    from app.db.base import SessionLocal

    register_user(client, email=email)
    session = SessionLocal()
    account = session.query(User).filter(User.email == email).first()
    account.role = UserRole.admin
    session.commit()
    session.close()
    resp = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    return auth_headers(resp.json()["access_token"])


def _seeker(db, *, email=None, created=None, **kw) -> User:
    user = User(
        email=email or f"{uuid.uuid4()}@realmail.co",
        password_hash="x",
        full_name="Amara Obi",
        role=UserRole.job_seeker,
        **kw,
    )
    if created is not None:
        # Converted here, because SQLite keeps the wall clock and drops the
        # offset while Postgres converts: a Lagos-aware value written
        # straight in reads back an hour out under the test database, and
        # the test would then be measuring that artefact rather than the
        # boundary it names. Both databases hold the same instant once it
        # is UTC.
        user.created_at = created.astimezone(timezone.utc)
    db.add(user)
    db.commit()
    return user


def _application(user: User, job: Job) -> Application:
    return Application(
        candidate_id=user.id,
        job_id=job.id,
        candidate_name=user.full_name,
        candidate_email=user.email,
        status=ApplicationStatus.pending,
    )


def _job(db) -> Job:
    job = Job(
        title="Backend Engineer", description="A description.", requirements=[],
        location="Lagos, Nigeria", job_type=JobType.full_time,
        experience_level=ExperienceLevel.mid, source="import",
        source_url=f"https://x.example/{uuid.uuid4()}", status=JobStatus.active,
    )
    db.add(job)
    db.commit()
    return job


# ---------- recording it at signup ----------

def test_the_campaign_is_stored_with_the_account(client, db_session):
    register_user(
        client,
        email="fromad@realmail.co",
        attribution={
            "source": "meta",
            "medium": "cpc",
            "campaign": "lagos-launch",
            "content": "video-a",
        },
    )

    user = db_session.query(User).filter(User.email == "fromad@realmail.co").one()

    assert user.utm_source == "meta"
    assert user.utm_medium == "cpc"
    assert user.utm_campaign == "lagos-launch"
    assert user.utm_content == "video-a"
    # The signup date is created_at; nothing separate records it.
    assert user.created_at is not None


def test_a_signup_with_no_campaign_is_not_an_error(client, db_session):
    """Somebody who typed the address in has no campaign, and that is a real
    answer rather than a missing one."""
    register_user(client, email="direct@realmail.co")

    user = db_session.query(User).filter(User.email == "direct@realmail.co").one()

    assert user.utm_source is None
    assert user.utm_campaign is None


def test_an_overlong_campaign_is_trimmed_not_refused(client, db_session):
    """These come from a query string anybody can write. Losing the tail of
    a campaign name costs a row in a report; refusing costs a customer."""
    resp = client.post("/api/auth/register", json={
        "email": "longutm@realmail.co",
        "password": "Str0ng!Passw0rd",
        "full_name": "Amara Obi",
        "role": "job_seeker",
        "attribution": {"source": "x" * 500, "campaign": "  spaced  "},
    })

    assert resp.status_code == 201
    user = db_session.query(User).filter(User.email == "longutm@realmail.co").one()
    assert len(user.utm_source) == 100
    assert user.utm_campaign == "spaced"


def test_a_blank_campaign_is_absence_not_a_source_called_space(client, db_session):
    register_user(client, email="blank@realmail.co", attribution={"source": "   "})

    user = db_session.query(User).filter(User.email == "blank@realmail.co").one()

    assert user.utm_source is None


# ---------- the counts ----------

def test_signups_are_counted_today_this_week_and_overall(db_session):
    now = datetime(2027, 3, 10, 14, 0, tzinfo=LAGOS)
    _seeker(db_session, created=now - timedelta(hours=2))
    _seeker(db_session, created=now - timedelta(days=3))
    _seeker(db_session, created=now - timedelta(days=30))

    report = growth.signup_report(db_session, now=now)

    assert report["signups"]["today"] == 1
    assert report["signups"]["last_7_days"] == 2
    assert report["signups"]["total"] == 3


def test_today_starts_at_lagos_midnight_not_utc(db_session):
    """The server runs on UTC and the business is in Lagos, an hour ahead,
    so the two disagree about which signups are today's.

    At 00:45 Lagos the Lagos day is three quarters of an hour old. The UTC
    day at that moment is the previous calendar date and nearly 24 hours
    old, so it holds almost all of Lagos's yesterday. An owner checking the
    overnight result of an ad on UTC boundaries reads yesterday's trading
    labelled as today's.

    Both signups here fall in the UTC day. Only the second is in the Lagos
    one, so a report that counts two is reading the wrong midnight.
    """
    now = datetime(2027, 3, 10, 0, 45, tzinfo=LAGOS)
    _seeker(db_session, created=datetime(2027, 3, 9, 11, 0, tzinfo=LAGOS))   # yesterday
    _seeker(db_session, created=datetime(2027, 3, 10, 0, 30, tzinfo=LAGOS))  # overnight

    report = growth.signup_report(db_session, now=now)

    assert report["signups"]["today"] == 1

    # Both really are on the same UTC day, so the assertion above is a claim
    # about the boundary rather than one the zones happen to agree on.
    as_utc_days = {
        datetime(2027, 3, 9, 11, 0, tzinfo=LAGOS).astimezone(timezone.utc).day,
        datetime(2027, 3, 10, 0, 30, tzinfo=LAGOS).astimezone(timezone.utc).day,
    }
    assert as_utc_days == {9}


def test_the_window_is_days_not_hours(db_session):
    """Seven calendar days including today, so a week of trading is a week
    of trading rather than a 168-hour window that takes half of day eight."""
    now = datetime(2027, 3, 10, 9, 0, tzinfo=LAGOS)
    _seeker(db_session, created=datetime(2027, 3, 4, 23, 0, tzinfo=LAGOS))  # 6 days back
    _seeker(db_session, created=datetime(2027, 3, 3, 23, 0, tzinfo=LAGOS))  # 7 days back

    report = growth.signup_report(db_session, now=now)

    assert report["signups"]["last_7_days"] == 1
    assert report["window_days"] == 7


# ---------- leaving our own accounts out ----------

def test_a_flagged_account_is_not_a_signup(db_session):
    _seeker(db_session, email="real@realmail.co")
    _seeker(db_session, email="mine@realmail.co", is_test=True)

    report = growth.signup_report(db_session)

    assert report["signups"]["total"] == 1


def test_an_account_matching_a_test_pattern_is_not_a_signup(db_session):
    """Patterns as well as a flag, because they work backwards over accounts
    that exist already — a flag nobody has set yet excludes nothing on the
    day the first ad runs."""
    _seeker(db_session, email="real2@realmail.co")
    _seeker(db_session, email="someone@example.com")
    _seeker(db_session, email="lily+test@gmail.com")

    report = growth.signup_report(db_session)

    assert report["signups"]["total"] == 1


def test_employers_and_admins_are_not_job_seeker_signups(db_session):
    _seeker(db_session, email="seeker@realmail.co")
    db_session.add(User(
        email="boss@realmail.co", password_hash="x", full_name="A Boss",
        role=UserRole.employer,
    ))
    db_session.commit()

    report = growth.signup_report(db_session)

    assert report["signups"]["total"] == 1


def test_a_pattern_cannot_smuggle_a_wildcard(db_session, monkeypatch):
    """A pattern is configuration and may contain the characters LIKE reads.
    An unescaped "_" would match any character and quietly exclude accounts
    nobody meant to exclude."""
    monkeypatch.setattr(settings, "ANALYTICS_TEST_EMAIL_PATTERNS", "a_c@")
    _seeker(db_session, email="abc@realmail.co")
    _seeker(db_session, email="a_c@realmail.co")

    report = growth.signup_report(db_session)

    assert report["signups"]["total"] == 1


# ---------- the breakdown ----------

def test_each_ad_gets_its_own_row(db_session):
    _seeker(db_session, utm_source="meta", utm_medium="cpc", utm_campaign="launch", utm_content="video-a")
    _seeker(db_session, utm_source="meta", utm_medium="cpc", utm_campaign="launch", utm_content="video-a")
    _seeker(db_session, utm_source="meta", utm_medium="cpc", utm_campaign="launch", utm_content="still-b")

    rows = growth.signup_report(db_session)["by_source"]

    assert len(rows) == 2
    assert rows[0]["content"] == "video-a"
    assert rows[0]["signups"] == 2


def test_unattributed_signups_are_a_row_not_a_gap(db_session):
    """Otherwise the rows do not add up to the total, and the first thing an
    owner does with this table is check that they do."""
    _seeker(db_session, utm_source="meta")
    _seeker(db_session)

    report = growth.signup_report(db_session)
    rows = report["by_source"]

    assert sum(r["signups"] for r in rows) == report["signups"]["total"]
    assert any(r["source"] is None for r in rows)


def test_the_unattributed_row_sorts_last_however_big_it_is(db_session):
    """It is the row an owner can act on least. On top it would push the ads
    they are paying for below the fold."""
    for _ in range(5):
        _seeker(db_session)
    _seeker(db_session, utm_source="meta")

    rows = growth.signup_report(db_session)["by_source"]

    assert rows[0]["source"] == "meta"
    assert rows[-1]["source"] is None


def test_an_ad_reports_first_applications_and_paid_upgrades(db_session):
    job = _job(db_session)
    applied = _seeker(db_session, utm_source="meta", utm_campaign="launch")
    paid = _seeker(db_session, utm_source="meta", utm_campaign="launch")
    _seeker(db_session, utm_source="meta", utm_campaign="launch")

    db_session.add(_application(applied, job))
    db_session.add(CreditLedgerEntry(
        user_id=paid.id, action="paystack_pass:ref_1", amount=300, balance_after=300,
    ))
    db_session.commit()

    row = growth.signup_report(db_session)["by_source"][0]

    assert row["signups"] == 3
    assert row["first_applications"] == 1
    assert row["paid_upgrades"] == 1


def test_a_second_application_is_not_a_second_first_application(db_session):
    """The column counts people who have applied, not applications: one
    enthusiastic signup must not read as an ad that produced several."""
    job_a, job_b = _job(db_session), _job(db_session)
    user = _seeker(db_session, utm_source="meta")
    db_session.add_all([_application(user, job_a), _application(user, job_b)])
    db_session.commit()

    row = growth.signup_report(db_session)["by_source"][0]

    assert row["first_applications"] == 1


def test_spending_credits_is_not_a_paid_upgrade(db_session):
    """Only money counts. A signup bonus and an unlock are both ledger rows,
    and counting either would report revenue that never arrived."""
    user = _seeker(db_session, utm_source="meta")
    db_session.add_all([
        CreditLedgerEntry(user_id=user.id, action="signup_bonus", amount=15, balance_after=15),
        CreditLedgerEntry(user_id=user.id, action="unlock_job", amount=-5, balance_after=10),
    ])
    db_session.commit()

    row = growth.signup_report(db_session)["by_source"][0]

    assert row["paid_upgrades"] == 0


def test_a_test_account_does_not_bring_its_ad_with_it(db_session):
    """The exclusion has to reach the breakdown as well as the totals, or the
    tiles and the table disagree about the same week."""
    _seeker(db_session, utm_source="meta", is_test=True)

    report = growth.signup_report(db_session)

    assert report["signups"]["total"] == 0
    assert report["by_source"] == []


# ---------- what the page is served ----------

def test_the_analytics_endpoint_carries_the_growth_block(client):
    admin_headers = _admin_headers(client, "growth-admin-1@example.com")
    body = client.get("/api/admin/analytics", headers=admin_headers).json()

    assert "growth" in body
    assert set(body["growth"]["signups"]) == {"today", "last_7_days", "total"}
    assert body["growth"]["timezone"] == settings.REPORTING_TIMEZONE


def test_an_admin_can_mark_an_account_as_a_test(client, db_session):
    admin_headers = _admin_headers(client, "growth-admin-2@example.com")
    user = _seeker(db_session, email="tomark@realmail.co")

    resp = client.put(
        f"/api/admin/users/{user.id}/test-account?is_test=true", headers=admin_headers
    )

    assert resp.status_code == 200
    assert resp.json()["is_test"] is True
    db_session.refresh(user)
    assert user.is_test is True
    assert growth.signup_report(db_session)["signups"]["total"] == 0


def test_marking_can_be_undone(client, db_session):
    admin_headers = _admin_headers(client, "growth-admin-3@example.com")
    user = _seeker(db_session, email="unmark@realmail.co", is_test=True)

    client.put(f"/api/admin/users/{user.id}/test-account?is_test=false", headers=admin_headers)

    db_session.refresh(user)
    assert user.is_test is False
    assert growth.signup_report(db_session)["signups"]["total"] == 1
