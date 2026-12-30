"""How an application would be submitted, and whether a machine could do it.

This decides whether to spend a month building an agent, so the one thing
it must never do is overstate the automatable share.
"""

import uuid

from app.models.enums import ExperienceLevel, JobStatus, JobType
from app.models.job import Job
from app.services.filing_routes import application_email, route_for


def _route(url=None, description="A role."):
    return route_for(source_url=url, description=description)


# ---------- the good case ----------

def test_an_address_in_the_listing_is_automatable(client):
    """Composing and sending a message, with the person's consent, is what a
    human assistant does. Nothing is circumvented."""
    route = _route("https://acme.test/jobs/1", "Send your CV to careers@acme.test")

    assert route.channel == "email"
    assert route.automatable is True
    assert route.address == "careers@acme.test"


def test_an_address_beats_the_url(client):
    """A listing on a board that still prints an address can be applied to by
    email without touching the board at all. That is the whole point."""
    route = _route("https://www.linkedin.com/jobs/view/1", "Email hr@acme.test to apply")

    assert route.channel == "email"
    assert route.automatable is True


# ---------- what it must not count ----------

def test_a_privacy_contact_is_not_an_application_route(client):
    """Counting boilerplate as a way to apply would overstate the share in
    the one direction this must not be wrong in."""
    route = _route("https://acme.test/jobs/1", "Questions? privacy@acme.test")

    assert route.channel != "email"
    assert application_email("Contact noreply@acme.test") is None


def test_a_board_is_not_automatable_however_easy_it_looks(client):
    """Their terms forbid it, and a ban takes down the address every
    application is filed under — for every customer at once."""
    for url in (
        "https://www.linkedin.com/jobs/view/1",
        "https://ng.indeed.com/viewjob?jk=1",
        "https://www.jobberman.com/listings/1",
    ):
        assert _route(url).automatable is False


def test_an_aggregator_is_counted_as_unknown_not_as_automatable(client):
    """It resolves to something else and which cannot be known without
    following it. A survey that flatters the share is worse than none."""
    route = _route("https://himalayas.app/companies/x/jobs/y")

    assert route.channel == "aggregator"
    assert route.automatable is False


def test_an_unknown_employer_site_is_not_assumed_to_be_a_form(client):
    route = _route("https://some-company.test/careers/3")

    assert route.channel == "employer_site"
    assert route.automatable is False


def test_a_listing_with_no_link_is_not_automatable(client):
    assert _route(None).automatable is False


# ---------- the ATS case ----------

def test_public_tracking_forms_are_automatable(client):
    for url in (
        "https://boards.greenhouse.io/acme/jobs/1",
        "https://jobs.lever.co/acme/1",
        "https://apply.workable.com/acme/j/1",
        "https://jobs.ashbyhq.com/acme/1",
    ):
        route = _route(url)
        assert route.channel == "ats_form", url
        assert route.automatable is True, url


def test_every_route_explains_itself(client):
    """A number nobody can interrogate does not change anyone's mind about a
    month of work."""
    for url in (None, "https://boards.greenhouse.io/a/jobs/1",
                "https://www.linkedin.com/jobs/view/1", "https://x.test/j/1"):
        assert len(_route(url).why) > 20


# ---------- the survey over real rows ----------

def test_the_survey_counts_what_is_there(client, db_session, capsys):
    from app.scripts import filing_survey

    for url, description in (
        ("https://boards.greenhouse.io/a/jobs/1", "Apply"),
        ("https://www.linkedin.com/jobs/view/2", "Apply"),
        ("https://acme.test/j/3", "Send your CV to jobs@acme.test"),
    ):
        db_session.add(Job(
            title="Role", company_name="Co", location="Remote", description=description,
            source="import", source_url=url, status=JobStatus.active,
            job_type=JobType.full_time, experience_level=ExperienceLevel.senior,
        ))
    db_session.commit()

    import sys
    argv = sys.argv
    sys.argv = ["filing_survey"]
    try:
        filing_survey.main()
    finally:
        sys.argv = argv

    out = capsys.readouterr().out
    assert "3 open listing(s)" in out
    assert "email" in out and "ats_form" in out and "job_board" in out
    # Two of the three are automatable; the board is not.
    assert "2 of 3 (67%)" in out


# ---------- the classification has to be checkable ----------

def test_a_country_domain_of_a_known_aggregator_is_one(client):
    """arbeitnow.fr is arbeitnow. Matching whole hostnames filed it as an
    unknown employer site, and fifteen thousand rows in the wrong bucket is
    a strategy decided on a typo."""
    route = _route("https://www.arbeitnow.fr/jobs/companies/akur8/product-engineer-paris-4")

    assert route.channel == "aggregator"


def test_an_unrelated_company_is_still_an_employer_site(client):
    """The brand match must not swallow everything with a dot in it."""
    assert _route("https://some-real-company.test/careers/1").channel == "employer_site"


def test_the_survey_can_list_its_hosts(client, db_session, capsys):
    """A survey nobody can check is a survey nobody should act on."""
    import sys

    from app.scripts import filing_survey

    db_session.add(Job(
        title="Role", company_name="Co", location="Remote", description="d",
        source="import", source_url="https://www.arbeitnow.fr/jobs/x",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior,
    ))
    db_session.commit()

    argv = sys.argv
    sys.argv = ["filing_survey", "--domains"]
    try:
        filing_survey.main()
    finally:
        sys.argv = argv

    assert "arbeitnow.fr" in capsys.readouterr().out


# ---------- surveying the application, not the page about it ----------

def test_a_resolved_listing_is_classified_on_where_you_apply(client, db_session, capsys):
    """Classifying on source_url put every listing in 'aggregator' and
    reported that nothing at all could be automated — true of the URL, not
    of the job."""
    import sys

    from app.scripts import filing_survey

    db_session.add(Job(
        title="Engineer", company_name="Acme", location="Remote", description="d",
        source="arbeitnow", source_url="https://www.arbeitnow.com/jobs/x",
        apply_url="https://boards.greenhouse.io/acme/jobs/9",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior,
    ))
    db_session.commit()

    argv = sys.argv
    sys.argv = ["filing_survey"]
    try:
        filing_survey.main()
    finally:
        sys.argv = argv

    out = capsys.readouterr().out
    assert "ats_form" in out
    assert "aggregator" not in out


def test_an_unresolved_listing_says_the_number_understates_things(client, db_session, capsys):
    import sys

    from app.scripts import filing_survey

    db_session.add(Job(
        title="Analyst", company_name="B", location="Remote", description="d",
        source="jobicy", source_url="https://jobicy.com/jobs/2",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.mid,
    ))
    db_session.commit()

    argv = sys.argv
    sys.argv = ["filing_survey"]
    try:
        filing_survey.main()
    finally:
        sys.argv = argv

    assert "understates what is reachable" in capsys.readouterr().out
