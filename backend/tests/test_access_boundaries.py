"""What a stranger, and the wrong logged-in person, can reach.

These codify an audit rather than a bug: every route was walked with no
login, with a plain job seeker's login, and with another user's login. They
are here so the answer stays the same after the next route is added.
"""

import uuid

from fastapi.testclient import TestClient

from app.models.application import Application
from app.models.enums import ExperienceLevel, JobStatus, JobType
from app.models.job import Job
from app.models.resume import Resume
from app.models.user import User
from tests.conftest import auth_headers, register_user

PERSONAL = [
    ("GET", "/api/resumes"),
    ("GET", "/api/resumes/me"),
    ("GET", "/api/applications/mine"),
    ("GET", "/api/users/preferences"),
    ("GET", "/api/auth/me"),
    ("GET", "/api/stats/me"),
    ("GET", "/api/billing/status"),
    ("GET", "/api/digest/preview"),
    ("GET", "/api/outreach/mine"),
    ("GET", "/api/interviews"),
]

ADMIN = [
    ("GET", "/api/admin/analytics"),
    ("GET", "/api/admin/users"),
    ("GET", "/api/admin/mailboxes"),
    ("GET", "/api/admin/supply"),
    ("GET", "/api/admin/concierge"),
    ("POST", "/api/admin/jobs/aggregate"),
    ("GET", "/api/health/detailed"),
]


def test_nobody_reads_a_cv_profile_or_application_without_logging_in(client):
    for method, path in PERSONAL:
        assert client.request(method, path).status_code in (401, 403), path


def test_a_job_seeker_cannot_reach_the_admin_surface(client):
    data = register_user(client, email="nosy@example.com")
    headers = auth_headers(data["access_token"])

    for method, path in ADMIN:
        assert client.request(method, path, headers=headers).status_code in (401, 403), path
        assert client.request(method, path).status_code in (401, 403), path


def test_one_user_cannot_touch_another_users_cv(client, db_session):
    """Scoped by owner in the query rather than checked afterwards, so a
    stranger's id is simply not found."""
    register_user(client, email="victim@example.com")
    attacker = register_user(client, email="attacker@example.com")
    headers = auth_headers(attacker["access_token"])
    victim = db_session.query(User).filter(User.email == "victim@example.com").one()

    cv = Resume(user_id=victim.id, label="My CV", raw_text="SECRET CV TEXT")
    db_session.add(cv)
    db_session.commit()

    assert client.patch(f"/api/resumes/{cv.id}", headers=headers,
                        json={"is_primary": True}).status_code == 404
    assert client.delete(f"/api/resumes/{cv.id}", headers=headers).status_code == 404
    db_session.refresh(cv)
    assert cv.raw_text == "SECRET CV TEXT"


def test_one_user_cannot_change_another_users_application(client, db_session):
    register_user(client, email="victim2@example.com")
    attacker = register_user(client, email="attacker2@example.com")
    headers = auth_headers(attacker["access_token"])
    victim = db_session.query(User).filter(User.email == "victim2@example.com").one()

    job = Job(title="Role", description="d", requirements=[], location="L",
              job_type=JobType.full_time, experience_level=ExperienceLevel.mid,
              source="internal", source_url=f"https://x.example/{uuid.uuid4()}",
              status=JobStatus.active)
    db_session.add(job)
    db_session.commit()
    row = Application(candidate_id=victim.id, job_id=job.id,
                      candidate_name="Victim", candidate_email=victim.email)
    db_session.add(row)
    db_session.commit()

    resp = client.put(f"/api/applications/{row.id}/status", headers=headers,
                      json={"status": "rejected"})

    assert resp.status_code in (403, 404)


def test_the_api_map_is_not_published_in_production(monkeypatch):
    """The schema and its interactive docs are every route, every field,
    served to anyone who asks — the fastest way to find the endpoints worth
    scraping. Useful while building, not next to a paywall."""
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    import importlib

    import app.main as main

    reloaded = importlib.reload(main)
    try:
        with TestClient(reloaded.app) as c:
            assert c.get("/docs").status_code == 404
            assert c.get("/openapi.json").status_code == 404
            # Still reachable: a load balancer needs it.
            assert c.get("/health").status_code == 200
    finally:
        monkeypatch.undo()
        importlib.reload(main)


def test_browsing_the_board_is_rate_limited():
    """Redaction makes a scrape less valuable; a limit makes it slow. The
    cheapest way to take the board is still to page through these two, so
    both carry one."""
    from app.routers import jobs

    for endpoint in (jobs.list_jobs, jobs.get_job):
        # slowapi records the limit on the function it wraps.
        assert getattr(endpoint, "_rate_limit_exempt", False) is False
        assert hasattr(endpoint, "__wrapped__"), endpoint.__name__
