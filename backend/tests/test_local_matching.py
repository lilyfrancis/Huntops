"""Scoring a CV with no model available.

Not a sample, and not somebody else's scores. A score is a claim about one
person's CV against one job; lending another user's across would make the
reason text describe skills the reader does not have, which is both false
and immediately obvious to them. Every number here is computed from the
words in this user's own CV against the words in this listing, so the reason
names an overlap they can check.

It knows less than reading does and scores flatter. That is the trade for
working on an empty provider balance, which is exactly when a new signup
decides whether the product works.
"""

import uuid
from unittest.mock import patch

from app.models.enums import ExperienceLevel, JobStatus, JobType
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.resume import Resume
from app.services import local_matching
from app.services.ai_client import AIResponseError

CV = """
Amara Obi — Backend Engineer. 7 years experience building Python and Django
services with PostgreSQL and Redis. Designed REST APIs, led migrations to
Docker and Kubernetes. Previously a data analyst working in SQL.
"""


def _resume(db=None, text=CV, **kw) -> Resume:
    return Resume(user_id=uuid.uuid4(), raw_text=text, label="CV", **kw)


def _job(title, requirements, level=ExperienceLevel.senior, **kw) -> Job:
    return Job(
        title=title, description="We are hiring.", requirements=requirements,
        location=kw.pop("location", "Remote"), job_type=JobType.full_time,
        experience_level=level, source="remotive",
        source_url=f"https://x.test/{uuid.uuid4()}", status=JobStatus.active, **kw,
    )


def test_a_job_the_cv_actually_covers_outscores_one_it_does_not():
    resume = _resume()
    backend = _job("Backend Engineer", ["Python", "Django", "PostgreSQL"])
    nursing = _job("Registered Nurse", ["Phlebotomy", "Triage", "Paediatrics"])

    good, _ = local_matching.score_job(resume, backend)
    bad, _ = local_matching.score_job(resume, nursing)

    assert good.overall_score > bad.overall_score + 25


def test_the_reason_names_the_overlap_it_found():
    """Checkable by the reader. A score with no stated basis is impossible
    to tell apart from a number made up."""
    resume = _resume()
    score, _ = local_matching.score_job(resume, _job("Backend Engineer", ["Python", "Django"]))

    assert "python" in score.reason.lower()
    assert "django" in score.reason.lower()


def test_a_cv_the_model_never_read_is_still_scoreable():
    """The case this exists for: a CV uploaded while the provider was down
    has no parsed skills at all, only its raw text."""
    resume = _resume(parsed_skills=[], experience_years=None)
    score, _ = local_matching.score_job(resume, _job("Backend Engineer", ["Python", "Django"]))

    assert score.skills_score > 50


def test_years_are_read_from_the_cv_text():
    assert local_matching.years_in("7 years experience building things") == 7
    # The largest span, not the first: a CV lists several and the total is
    # the one that matters.
    assert local_matching.years_in("3 years at X, then 9 years at Y") == 9
    # A date range misread as a duration.
    assert local_matching.years_in("2019 years") is None
    assert local_matching.years_in("no numbers here") is None


def test_being_under_qualified_costs_more_than_being_over_qualified():
    junior_cv = _resume(text="1 year experience with Python and Django.")
    senior_cv = _resume(text="15 years experience with Python and Django.")
    senior_role = _job("Senior Backend Engineer", ["Python", "Django"], ExperienceLevel.senior)

    under, _ = local_matching.score_job(junior_cv, senior_role)
    over, _ = local_matching.score_job(senior_cv, senior_role)

    assert over.experience_score > under.experience_score


def test_a_job_closed_to_this_applicant_is_marked_down():
    resume = _resume()
    us_only = _job("Backend Engineer", ["Python"], is_remote=True, restricted_to="US")
    open_to_all = _job("Backend Engineer", ["Python"], is_remote=True, restricted_to=None)

    closed, _ = local_matching.score_job(resume, us_only, eligibility=["Nigeria"])
    opened, _ = local_matching.score_job(resume, open_to_all, eligibility=["Nigeria"])

    assert closed.location_score < opened.location_score
    assert "where you are" in closed.reason


def test_a_listing_with_no_stated_requirements_does_not_score_zero():
    """Absence of a requirements list is not evidence of a bad fit, and
    half the aggregated listings have none."""
    resume = _resume()
    score, _ = local_matching.score_job(resume, _job("Backend Engineer", []))

    assert score.skills_score >= 50


def test_every_score_stays_in_range():
    resume = _resume()
    for job in (
        _job("Backend Engineer", ["Python"] * 20),
        _job("Nurse", []),
        _job("Chief Executive", ["Leadership"], ExperienceLevel.executive),
    ):
        score, _ = local_matching.score_job(resume, job)
        assert 0 <= score.overall_score <= 100
        assert 0 <= score.skills_score <= 100
        assert 0 <= score.experience_score <= 100
        assert 0 <= score.location_score <= 100


# ---------- how it plugs in, and how it is undone ----------

def test_the_page_falls_back_instead_of_showing_nothing(client, db_session):
    from app.db.base import SessionLocal
    from tests.conftest import register_user

    data = register_user(client, email="fallback@example.com")
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    user_id = uuid.UUID(data["user"]["id"])

    db_session.add(_job("Backend Engineer", ["Python", "Django", "PostgreSQL"]))
    db_session.commit()
    session = SessionLocal()
    try:
        session.add(Resume(user_id=user_id, raw_text=CV, label="CV", parse_status="pending"))
        session.commit()
    finally:
        session.close()

    with patch("app.services.matching.score_jobs", side_effect=AIResponseError("credit balance too low")):
        body = client.get("/api/ai/match-jobs", headers=headers).json()

    assert len(body["matches"]) == 1
    session = SessionLocal()
    try:
        assert session.query(JobMatch).filter(JobMatch.user_id == user_id).one().scored_by == "heuristic"
    finally:
        session.close()


def test_the_model_later_upgrades_only_what_it_has_not_read(db_session):
    """Credit coming back must not re-score what the model already read, and
    must not leave the heuristic rows behind for ever."""
    from app.models.user import User
    from app.models.user_preference import UserPreference
    from app.services import matching, preferences

    user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x",
                full_name="Amara Obi", role="job_seeker")
    db_session.add(user)
    db_session.flush()
    db_session.add(UserPreference(user_id=user.id))

    by_model = _job("Read already", ["Python"])
    by_overlap = _job("Scored locally", ["Python"])
    fresh = _job("Never seen", ["Python"])
    for job in (by_model, by_overlap, fresh):
        db_session.add(job)
    db_session.flush()
    for job, who in ((by_model, "ai"), (by_overlap, "heuristic")):
        db_session.add(JobMatch(
            user_id=user.id, job_id=job.id, fit_score=70, skills_score=70,
            experience_score=70, geo_score=70, reason="r", scored_by=who,
        ))
    db_session.commit()

    prefs = preferences.get_or_create(db_session, user)
    titles = {
        j.title
        for j in matching.unscored_for(
            db_session, user, preferences.feed_query(db_session, prefs), 10, ai_only=True
        )
    }

    assert titles == {"Scored locally", "Never seen"}
