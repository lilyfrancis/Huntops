"""Finding the link somebody actually applies through.

Every feed hands over its own page about a job rather than the employer's
application. The product has been sending people — and whoever files on
their behalf — to a page from which they still had to find the real
application by hand.
"""

import uuid

import pytest

from app.models.enums import ExperienceLevel, JobStatus, JobType
from app.models.job import Job
from app.services.apply_links import is_about_applying_not_an_application  # noqa: F401
from app.services.apply_links import from_feed, from_page

AGGREGATOR = "https://www.arbeitnow.com/jobs/companies/acme/engineer"


def _page(*anchors: str) -> str:
    return "<html><body>" + "".join(anchors) + "</body></html>"


# ---------- what a feed already gives us ----------

def test_a_feed_that_publishes_the_apply_link_is_believed():
    """Free and exact, where reading the page costs a request and a guess.
    RemoteOK publishes this and it was being dropped on the floor."""
    assert from_feed({"apply_url": "https://jobs.lever.co/acme/1"}) == "https://jobs.lever.co/acme/1"


def test_a_feed_without_one_says_so():
    assert from_feed({"url": "https://jobicy.com/jobs/2"}) is None


def test_a_feed_field_that_is_not_a_link_is_ignored():
    """Some feeds put 'Apply on our website' in that field."""
    assert from_feed({"apply_url": "Apply on our website"}) is None
    assert from_feed({"apply_url": None}) is None


# ---------- reading the aggregator's page ----------

def test_an_applicant_tracking_host_wins():
    """As close to certain as this gets."""
    found = from_page(
        _page('<a href="/jobs/next">More jobs</a>',
              '<a href="https://boards.greenhouse.io/acme/jobs/9">Apply now</a>'),
        AGGREGATOR,
    )

    assert found == "https://boards.greenhouse.io/acme/jobs/9"


def test_the_aggregator_own_links_are_never_the_application():
    """Its navigation, its other listings, its footer."""
    found = from_page(
        _page('<a href="https://www.arbeitnow.com/jobs/other">Apply to this one</a>'),
        AGGREGATOR,
    )

    assert found is None


def test_social_and_tracking_links_are_never_the_application():
    found = from_page(
        _page('<a href="https://facebook.com/sharer?u=x">Share this job</a>',
              '<a href="https://twitter.com/intent/tweet">Tweet</a>'),
        AGGREGATOR,
    )

    assert found is None


def test_a_careers_page_counts_when_the_anchor_says_apply():
    found = from_page(
        _page('<a href="https://acme.test/careers/engineer">Apply for this position</a>'),
        AGGREGATOR,
    )

    assert found == "https://acme.test/careers/engineer"


def test_an_unsure_page_returns_nothing_rather_than_a_guess():
    """A wrong apply link is worse than no apply link: it sends a real
    application into the void and the person believes it arrived."""
    found = from_page(
        _page('<a href="https://acme.test/">Acme home</a>',
              '<a href="https://acme.test/about">About us</a>'),
        AGGREGATOR,
    )

    assert found is None


def test_the_strongest_candidate_wins_not_the_first():
    """Scored rather than matched, so a stray link containing the word
    'jobs' does not beat the real application."""
    found = from_page(
        _page('<a href="https://acme.test/jobs">See our jobs</a>',
              '<a href="https://jobs.lever.co/acme/7">Apply</a>'),
        AGGREGATOR,
    )

    assert found == "https://jobs.lever.co/acme/7"


def test_a_relative_link_is_resolved_against_the_page():
    found = from_page(
        _page('<a href="//boards.greenhouse.io/acme/jobs/3">Apply now</a>'),
        AGGREGATOR,
    )

    assert found == "https://boards.greenhouse.io/acme/jobs/3"


def test_broken_markup_does_not_raise():
    """These are other people's pages; some of them are a mess."""
    assert from_page("<<<not html", AGGREGATOR) is None
    assert from_page("", AGGREGATOR) is None


# ---------- what the rest of the product does with it ----------

def test_the_queue_hands_over_the_application_when_we_have_it(db_session):
    """Without it, whoever files this starts on a page about the job and
    has to find the real form themselves — every time."""
    from app.schemas.application import ConciergeQueueItem

    assert "apply_url" in ConciergeQueueItem.model_fields


def test_a_locked_job_does_not_leak_the_application(db_session):
    """A real apply link left visible would be a way to reach the employer
    without ever unlocking anything."""
    from app.services import visibility

    job = Job(
        title="Engineer", company_name="Acme", location="Remote", description="d",
        source="arbeitnow", source_url=AGGREGATOR,
        apply_url="https://boards.greenhouse.io/acme/jobs/9",
        status=JobStatus.active, job_type=JobType.full_time,
        experience_level=ExperienceLevel.senior,
    )

    assert visibility.redact(job)["apply_url"] is None


def test_an_unlocked_job_serves_it(db_session):
    from app.schemas.job import JobOut

    assert "apply_url" in JobOut.model_fields


# ---------- the aggregator's own apply endpoint ----------
#
# These were rejected wholesale, and they are how most aggregators work:
# the click is routed through them so it can be counted, then redirected to
# the employer. Excluding same-host links made the commonest pattern
# invisible, which is most of why the first live run resolved only one
# listing in seven.

def test_an_apply_endpoint_on_the_aggregator_counts():
    found = from_page(_page('<a href="/jobs/acme-engineer/apply">Apply now</a>'), AGGREGATOR)

    assert found == "https://www.arbeitnow.com/jobs/acme-engineer/apply"


def test_a_short_redirect_path_counts():
    """RemoteOK and others bounce through /l/<id>."""
    found = from_page(
        _page('<a href="https://remoteok.com/l/992118">Apply</a>'),
        "https://remoteok.com/remote-jobs/x",
    )

    assert found == "https://remoteok.com/l/992118"


def test_the_aggregator_navigation_is_still_not_an_application():
    """Allowing its own domain must not let every link back in."""
    found = from_page(
        _page('<a href="https://www.arbeitnow.com/jobs/other">Apply to this one</a>',
              '<a href="https://www.arbeitnow.com/companies">Browse companies</a>'),
        AGGREGATOR,
    )

    assert found is None


def test_an_apply_endpoint_outscores_a_plain_careers_page():
    found = from_page(
        _page('<a href="https://acme.test/careers">Careers</a>',
              '<a href="/jobs/x/apply">Apply</a>'),
        AGGREGATOR,
    )

    assert found == "https://www.arbeitnow.com/jobs/x/apply"


# ---------- showing the working ----------

def test_the_candidates_can_be_inspected():
    """A classifier nobody can inspect is one nobody should trust, and the
    first run of this resolved one listing in seven without saying why."""
    from app.services.apply_links import candidates

    rows = candidates(
        _page('<a href="https://boards.greenhouse.io/acme/jobs/9">Apply now</a>',
              '<a href="https://acme.test/about">About</a>'),
        AGGREGATOR,
    )

    assert rows[0][1] == "https://boards.greenhouse.io/acme/jobs/9"
    assert rows[0][2] == "Apply now"
    assert rows[0][0] >= 4


def test_a_page_with_no_links_explains_itself_as_empty():
    from app.services.apply_links import candidates

    assert candidates("<html><body><p>Nothing here</p></body></html>", AGGREGATOR) == []


def test_own_host_is_recognised_for_following():
    from app.services.apply_links import is_own_host

    assert is_own_host("https://www.arbeitnow.com/jobs/x/apply", "www.arbeitnow.com")
    assert not is_own_host("https://boards.greenhouse.io/acme/9", "www.arbeitnow.com")


# ---------- a link that is not an application ----------

def test_a_template_advert_is_not_an_apply_link():
    """Fifteen unrelated jobs resolved to one Kanban template page, because
    "job-application" is in its path. A wrong link is worse than none: it
    takes somebody's application somewhere nothing is listening."""
    page = '<a href="https://hitet.com/templates/job-application-kanban">Job application template</a>'

    assert from_page(page, "https://jobicy.com/jobs/1") is None


def test_pages_about_applying_are_all_refused():
    for path in ("/templates/job-application", "/blog/how-to-apply", "/resources/apply-tips",
                 "/guides/application", "/pricing", "/login"):
        assert is_about_applying_not_an_application(f"https://x.test{path}"), path


def test_a_real_application_still_wins():
    """The refusal must not be so broad that it eats the thing we want.
    Greenhouse and Lever URLs carry "jobs" and "apply" in their paths."""
    for url in ("https://job-boards.greenhouse.io/acme/jobs/4001",
                "https://jobs.lever.co/acme/123/apply",
                "https://jobs.ashbyhq.com/acme/abc-123/application"):
        assert not is_about_applying_not_an_application(url), url


def test_a_shared_link_is_rejected_at_the_point_of_saving(db_session):
    """The pattern list only knows the adverts we have already met. A link
    several unrelated jobs resolve to is the general shape of the fault."""
    from app.models.enums import ExperienceLevel, JobStatus, JobType
    from app.models.job import Job
    from app.scripts.resolve_apply_links import SHARED_IS_WRONG, _shared_with_others

    shared = "https://somewhere.test/a-page-on-every-listing"
    jobs = []
    for n in range(4):
        job = Job(
            title=f"Role {n}", company_name=f"Co {n}", source="test",
            description="x", location="Remote",
            source_url=f"https://agg.test/jobs/{n}", status=JobStatus.active,
            job_type=JobType.full_time, experience_level=ExperienceLevel.mid,
            apply_url=shared,
        )
        db_session.add(job)
        jobs.append(job)
    db_session.commit()

    assert _shared_with_others(db_session, shared, jobs[0].id) >= SHARED_IS_WRONG
    assert _shared_with_others(db_session, "https://unique.test/x", jobs[0].id) == 0
