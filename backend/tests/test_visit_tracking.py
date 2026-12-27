"""Counting visits, so a signup figure has a denominator.

An ad that brings a thousand people and converts five looks identical, in a
signup table, to one that brings a hundred and converts five. These cover
the count, what it refuses to store, and the row that matters most: an ad
with visits and no signups at all.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.models.site_visit import SiteVisit
from app.services import growth

settings = get_settings()
LAGOS = ZoneInfo("Africa/Lagos")


def _visit(db, *, when=None, key="v1", **kw) -> SiteVisit:
    visit = SiteVisit(visitor_key=key, landing_path=kw.pop("landing_path", "/"), **kw)
    if when is not None:
        visit.visited_at = when.astimezone(timezone.utc)
    db.add(visit)
    db.commit()
    return visit


# ---------- recording one ----------

def test_a_visit_is_recorded(client, db_session):
    resp = client.post("/api/track/visit", json={
        "visitor_key": "abc-123",
        "landing_path": "/",
        "source": "meta",
        "medium": "cpc",
        "campaign": "lagos-launch",
        "content": "video-a",
        "referrer": "https://www.facebook.com/some/feed?story=private",
    })

    assert resp.status_code == 204
    visit = db_session.query(SiteVisit).one()
    assert visit.utm_source == "meta"
    assert visit.utm_content == "video-a"


def test_only_the_referring_host_is_kept(client, db_session):
    """Another site's full URL can carry its own users' data in the query
    string, and none of that is ours to keep."""
    client.post("/api/track/visit", json={
        "visitor_key": "abc-123",
        "referrer": "https://www.facebook.com/feed?story_fbid=12345&id=67890",
    })

    visit = db_session.query(SiteVisit).one()

    assert visit.referrer_host == "www.facebook.com"
    assert "story_fbid" not in (visit.referrer_host or "")


def test_the_query_string_is_dropped_from_the_landing_path(client, db_session):
    """The campaign is already stored in its own columns. A second, less
    structured copy only gives the two something to disagree about."""
    client.post("/api/track/visit", json={
        "visitor_key": "abc-123",
        "landing_path": "/jobs?utm_source=meta&q=engineer",
    })

    assert db_session.query(SiteVisit).one().landing_path == "/jobs"


def test_our_own_pages_are_not_a_referrer(client, db_session):
    """This fires once a session, so an internal referrer means the session
    began elsewhere — recording it would invent traffic from ourselves."""
    client.post(
        "/api/track/visit",
        json={"visitor_key": "abc-123", "referrer": "http://testserver/pricing"},
    )

    assert db_session.query(SiteVisit).one().referrer_host is None


def test_a_visit_needs_no_account(client):
    """A visitor has no account yet, which is the entire point of counting
    them."""
    resp = client.post("/api/track/visit", json={"visitor_key": "anon"})

    assert resp.status_code == 204


def test_junk_in_the_visitor_key_cannot_become_a_row(client, db_session):
    client.post("/api/track/visit", json={"visitor_key": "<script>alert(1)</script>"})

    key = db_session.query(SiteVisit).one().visitor_key

    assert "<" not in key and ">" not in key


def test_an_overlong_field_is_trimmed_rather_than_refused(client, db_session):
    """A visit is a number, not a transaction. Refusing one because a
    mangled link carried a kilobyte of query string loses the count and
    protects nothing, so every field trims to its column width and nothing
    here returns a 422 on length."""
    resp = client.post("/api/track/visit", json={
        "visitor_key": "k" * 500,
        "campaign": "x" * 5000,
        "referrer": "https://ref.example/" + "y" * 5000,
    })

    assert resp.status_code == 204
    visit = db_session.query(SiteVisit).one()
    assert len(visit.visitor_key) == 64
    assert len(visit.utm_campaign) == 100
    assert visit.referrer_host == "ref.example"


# ---------- the counts ----------

def test_visits_are_counted_today_this_week_and_overall(db_session):
    now = datetime(2027, 3, 10, 14, 0, tzinfo=LAGOS)
    _visit(db_session, when=now - timedelta(hours=2))
    _visit(db_session, when=now - timedelta(days=3))
    _visit(db_session, when=now - timedelta(days=40))

    report = growth.visit_report(db_session, now=now)

    assert report["visits"]["today"] == 1
    assert report["visits"]["last_7_days"] == 2
    assert report["visits"]["total"] == 3


def test_visits_and_visitors_are_different_numbers(db_session):
    """Forty visits from one person is an ad that found nobody, and a single
    figure cannot say which it is."""
    _visit(db_session, key="same")
    _visit(db_session, key="same")
    _visit(db_session, key="other")

    report = growth.visit_report(db_session)

    assert report["visits"]["total"] == 3
    assert report["visitors"] == 2


def test_visit_days_start_at_the_same_midnight_as_signups(db_session):
    """Two figures on one page, read together. Different boundaries would
    make the conversion rate between them quietly wrong."""
    now = datetime(2027, 3, 10, 0, 45, tzinfo=LAGOS)
    _visit(db_session, when=datetime(2027, 3, 9, 11, 0, tzinfo=LAGOS))
    _visit(db_session, when=datetime(2027, 3, 10, 0, 30, tzinfo=LAGOS))

    assert growth.visit_report(db_session, now=now)["visits"]["today"] == 1


# ---------- the breakdown ----------

def test_an_ad_reports_its_visits_beside_its_signups(db_session):
    from tests.test_signup_attribution import _seeker

    _seeker(db_session, utm_source="meta", utm_campaign="launch")
    for n in range(4):
        _visit(db_session, key=f"k{n}", utm_source="meta", utm_campaign="launch")

    row = growth.signup_report(db_session)["by_source"][0]

    assert row["visits"] == 4
    assert row["signups"] == 1


def test_an_ad_that_converted_nobody_still_gets_a_row(db_session):
    """The single most important row on the page: budget spent, nobody
    signed up. Looking visits up per signup group would leave it off the
    table entirely, which is the one way this report could mislead.
    """
    _visit(db_session, key="k1", utm_source="meta", utm_campaign="dud")
    _visit(db_session, key="k2", utm_source="meta", utm_campaign="dud")

    rows = growth.signup_report(db_session)["by_source"]

    assert len(rows) == 1
    assert rows[0]["campaign"] == "dud"
    assert rows[0]["visits"] == 2
    assert rows[0]["signups"] == 0


def test_a_spending_campaign_outranks_a_quiet_one(db_session):
    """Sorted so a campaign that is spending and not converting rises rather
    than sinks out of sight."""
    for n in range(50):
        _visit(db_session, key=f"burn{n}", utm_source="meta", utm_campaign="burning-money")
    _visit(db_session, key="q", utm_source="google", utm_campaign="quiet")

    rows = growth.signup_report(db_session)["by_source"]

    assert rows[0]["campaign"] == "burning-money"


def test_the_report_the_page_gets_carries_visits(client, db_session):
    from tests.test_signup_attribution import _admin_headers

    headers = _admin_headers(client, "visits-admin@example.com")
    _visit(db_session, key="k1")

    growth_block = client.get("/api/admin/analytics", headers=headers).json()["growth"]

    assert growth_block["visits"]["total"] == 1
    assert "visitors" in growth_block


# ---------- not keeping it forever ----------

def test_old_visits_are_pruned(db_session):
    """This table grows with traffic rather than signups: an ad campaign
    that works fills it faster than anything else in the database."""
    now = datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc)
    _visit(db_session, key="old", when=now - timedelta(days=settings.VISIT_RETENTION_DAYS + 1))
    _visit(db_session, key="recent", when=now - timedelta(days=1))

    removed = growth.prune_visits(db_session, now=now)

    assert removed == 1
    assert db_session.query(SiteVisit).one().visitor_key == "recent"


def test_retention_of_zero_keeps_everything(db_session, monkeypatch):
    monkeypatch.setattr(settings, "VISIT_RETENTION_DAYS", 0)
    now = datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc)
    _visit(db_session, key="ancient", when=now - timedelta(days=5000))

    assert growth.prune_visits(db_session, now=now) == 0
    assert db_session.query(SiteVisit).count() == 1
