"""What the signup form asks for has to survive the journey.

The register page collected eligibility and work mode, rendered both, and
then left them out of the payload it sent. Eligibility above all is the one
that mattered: it is asked first, and asked at signup rather than later,
precisely because it decides whether a listing is applicable at all. Losing
it meant every new account landed on exactly the feed the question exists to
prevent — a Nigerian user, on day one, looking at US-only roles.

These assert the server end of that contract: that each field the form
collects is accepted at registration and is readable afterwards.
"""

from app.models.user import User
from app.models.user_preference import UserPreference
from tests.conftest import auth_headers, register_user


def _prefs_of(db_session, email: str) -> UserPreference:
    user = db_session.query(User).filter(User.email == email).one()
    return db_session.query(UserPreference).filter(UserPreference.user_id == user.id).one()


def test_everything_the_form_asks_is_stored(client, db_session):
    register_user(
        client,
        email="onboarded@example.com",
        preferences={
            "eligibility": ["Nigeria"],
            "work_modes": ["onsite", "hybrid"],
            "target_markets": ["Nigeria"],
            "locations": ["Lagos"],
            "lanes": ["engineering"],
            "job_types": ["full_time"],
        },
    )

    prefs = _prefs_of(db_session, "onboarded@example.com")

    assert prefs.eligibility == ["Nigeria"]
    assert prefs.work_modes == ["onsite", "hybrid"]
    assert prefs.target_markets == ["Nigeria"]
    assert prefs.locations == ["Lagos"]
    assert prefs.lanes == ["engineering"]
    assert prefs.job_types == ["full_time"]


def test_the_account_reads_back_what_it_chose(client):
    """Not only written — served. A value stored and not returned is the
    same bug one layer further along: the settings page would show the
    question unanswered and the next save would clear it."""
    data = register_user(
        client,
        email="readback@example.com",
        preferences={"eligibility": ["Nigeria"], "work_modes": ["remote"]},
    )

    body = client.get(
        "/api/users/preferences", headers=auth_headers(data["access_token"])
    ).json()

    assert body["eligibility"] == ["Nigeria"]
    assert body["work_modes"] == ["remote"]


def test_a_signup_that_answers_nothing_is_still_valid(client, db_session):
    """The questions are skippable, and an empty answer must not be stored
    as a filter that admits nothing."""
    register_user(client, email="skipped@example.com", preferences={"eligibility": []})

    prefs = _prefs_of(db_session, "skipped@example.com")

    assert prefs.eligibility in ([], None)


def test_eligibility_narrows_the_feed_from_the_first_visit(client, db_session):
    """The whole point of asking at signup. A US-only listing must not reach
    an account that said it can work in Nigeria."""
    from app.models.enums import ExperienceLevel, JobStatus, JobType
    from app.models.job import Job
    from app.services import preferences as preference_service

    common = dict(
        title="Backend Engineer", description="A description.", requirements=[],
        job_type=JobType.full_time, experience_level=ExperienceLevel.mid,
        source="import", status=JobStatus.active,
    )
    db_session.add_all([
        Job(**common, company_name="Paystack", source_url="https://x.test/1",
            location="Lagos, Nigeria", restricted_to="Nigeria"),
        Job(**common, company_name="Acme", source_url="https://x.test/2",
            location="Remote (US only)", restricted_to="United States"),
    ])
    db_session.commit()

    register_user(
        client, email="narrowed@example.com", preferences={"eligibility": ["Nigeria"]}
    )
    prefs = _prefs_of(db_session, "narrowed@example.com")

    query = preference_service.apply_to_query(db_session.query(Job), prefs)
    companies = {j.company_name for j in query.all()}

    assert "Paystack" in companies
    assert "Acme" not in companies
