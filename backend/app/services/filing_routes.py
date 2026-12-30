"""How an application to a given listing would actually be submitted.

The question behind this is whether building an agent to apply on people's
behalf is worth the months it would take, and that question has been
answered by intuition every time it has come up. It should not be. The
answer is a property of the supply, and the supply is sitting in the jobs
table.

So this classifies a listing by how an application to it would have to be
made, and says plainly whether a machine could do it:

  * An address in the listing is the good case. "Send your CV to
    careers@..." is a message we could compose and send ourselves, with the
    person's consent, exactly as a human assistant would. Nothing is
    circumvented and nothing forbids it.

  * A public applicant-tracking form (Greenhouse, Lever, Workable and the
    rest) is a form on a page. Automatable in principle, with real
    maintenance cost and real anti-bot friction, and worth attempting only
    if it turns out to be a large share.

  * A job board or a LinkedIn listing is neither. Those sites prohibit
    automated access in their terms, and an account banned for scripting
    would take down the address every application is filed under — for
    every customer at once. The engineering is possible; it is the
    consequence that rules it out.

  * An aggregator link resolves to one of the above, and which one cannot
    be known without following it. Counted honestly as unknown rather than
    guessed, because a survey that flatters the automatable share is worse
    than no survey.
"""

import re
from dataclasses import dataclass
from urllib.parse import urlparse

# Applicant-tracking systems that host a public application form.
ATS_HOSTS = (
    "greenhouse.io", "lever.co", "workable.com", "ashbyhq.com", "bamboohr.com",
    "recruitee.com", "teamtailor.com", "breezy.hr", "smartrecruiters.com",
    "jazz.co", "applytojob.com", "personio.com", "workday.com", "icims.com",
    # Added from what the resolver actually turned up in this database,
    # rather than from a list of what the market is supposed to use.
    "join.com", "pinpointhq.com", "jobvite.com", "taleo.net", "myworkdayjobs.com",
    "successfactors.com", "eightfold.ai", "rippling.com", "factorialhr.com",
    "hibob.com", "comeet.co", "workforcenow.adp.com", "paylocity.com",
)

# Sites whose terms forbid automated access. Listed by name because the
# reason they are excluded is legal, not technical.
BOARD_HOSTS = (
    "linkedin.com", "indeed.com", "indeedemail.com", "glassdoor.com",
    "ziprecruiter.com", "jobberman.com", "myjobmag.com", "hotnigerianjobs.com",
    "jobzilla.ng", "brightermonday.co.ke", "monster.com", "dice.com",
)

# Aggregators: the real application lives one hop further on.
AGGREGATOR_HOSTS = (
    "himalayas.app", "remotive.com", "remoteok.com", "jobicy.com",
    "weworkremotely.com", "arbeitnow.com", "adzuna.com", "workingnomads.com",
    "jobspresso.co", "nodesk.co", "justremote.co", "remote.co", "flexjobs.com",
    "wellfound.com", "angel.co", "ycombinator.com", "jobgether.com",
)

# The same aggregators under other country domains. arbeitnow.fr is
# arbeitnow; matching whole hostnames filed it as an unknown employer, and
# fifteen thousand rows in the wrong bucket is a strategy decided on a typo.
AGGREGATOR_BRANDS = (
    "arbeitnow", "adzuna", "remotive", "jobicy", "remoteok", "himalayas",
    "weworkremotely", "jobgether", "workingnomads",
)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

# Addresses that are never where an application goes. A survey that counted
# a privacy-policy contact as an application route would overstate the
# automatable share, which is the one direction it must not be wrong in.
_NOT_FOR_APPLICATIONS = (
    "noreply", "no-reply", "donotreply", "privacy", "unsubscribe",
    "webmaster", "abuse", "postmaster", "legal", "press", "media@",
)


@dataclass(frozen=True)
class Route:
    channel: str
    automatable: bool
    # Why, in words, for the survey's output. A number nobody can interrogate
    # does not change anybody's mind about a month of work.
    why: str
    address: str | None = None


def application_email(text: str | None) -> str | None:
    """An address a CV could be sent to, if the listing names one."""
    if not text:
        return None
    for found in _EMAIL.findall(text):
        lowered = found.lower()
        if any(bad in lowered for bad in _NOT_FOR_APPLICATIONS):
            continue
        return found
    return None


def _host(url: str | None) -> str:
    if not url:
        return ""
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _matches(host: str, suffixes: tuple[str, ...]) -> bool:
    return any(host == s or host.endswith("." + s) for s in suffixes)


def _brand(host: str, brands: tuple[str, ...]) -> bool:
    """Whether the host is a known site under any country domain.

    Compared against the registrable name rather than the whole host, so
    arbeitnow.fr and arbeitnow.com land in the same place. Deliberately a
    separate list from the exact matches: this one can produce a false
    positive on an unrelated company that happens to share a name, and
    keeping it separate makes that visible rather than buried.
    """
    parts = host.split(".")
    return any(part in brands for part in parts)


def route_for(*, source_url: str | None, description: str | None) -> Route:
    """How an application to this listing would be made.

    The address is checked first and beats the URL. A listing hosted on a
    board that still prints "send your CV to careers@" can be applied to by
    email without touching the board at all, and that is the whole point of
    looking.
    """
    address = application_email(description)
    if address:
        return Route(
            channel="email",
            automatable=True,
            why="The listing names an address to send a CV to.",
            address=address,
        )

    host = _host(source_url)
    if not host:
        return Route("unknown", False, "No link to apply through.")
    if _matches(host, ATS_HOSTS):
        return Route(
            "ats_form", True,
            "A public applicant-tracking form. Scriptable, with upkeep and anti-bot friction.",
        )
    if _matches(host, BOARD_HOSTS):
        return Route(
            "job_board", False,
            "A board whose terms forbid automated access. A ban would take down "
            "the address every application is filed under, for every customer.",
        )
    if _matches(host, AGGREGATOR_HOSTS) or _brand(host, AGGREGATOR_BRANDS):
        return Route(
            "aggregator", False,
            "An aggregator — the real application is one hop further on, and "
            "which kind cannot be known without following it.",
        )
    return Route(
        "employer_site", False,
        "The employer's own site. Some are a form, some are a login; it varies "
        "per employer, so no single approach covers them.",
    )
