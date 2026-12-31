"""Finding the link somebody actually applies through.

The feeds hand over their own page about a job, not the employer's
application. Every one of them: Remotive, RemoteOK, Arbeitnow, Jobicy and
the rest all give a `url` pointing back at themselves. So the product has
been sending people — and whoever files on their behalf — to a page about
the job, from which they still have to find the real application by hand.
That hop is a large part of why filing one takes forty minutes, and it is
why no automation is possible: you cannot submit to a URL you do not have.

Two ways to get it, cheapest first.

Some feeds include it and we were discarding it. Reading a field costs
nothing and is exact, so that is tried before any fetching.

Otherwise the aggregator's page has to be read, and the outbound link
picked out of it. Deliberately not a per-site scraper: each of those is a
small bet that one company's markup will not change, and six of them is six
things to repair. Instead the page's links are scored on what an apply link
actually looks like — pointing off the aggregator's own domain, at an
applicant-tracking host or a careers path, under anchor text that says
apply. That generalises to the next aggregator without new code, and when
it is unsure it says so rather than guessing, because a wrong apply link is
worse than none: it sends a real application into the void.
"""

import logging
import re
from urllib.parse import urljoin, urlparse

from lxml import html as lxml_html

from app.services.filing_routes import ATS_HOSTS, _host, _matches

logger = logging.getLogger(__name__)

# Fields the feeds use when they do give the real link. Checked in order.
FEED_FIELDS = ("apply_url", "applyUrl", "apply_link", "applicationUrl", "url_apply")

# Never an application: the aggregator's own furniture, trackers and socials.
NEVER = (
    "facebook.com", "twitter.com", "x.com", "linkedin.com/company", "instagram.com",
    "youtube.com", "t.me", "wa.me", "google.com", "gstatic.com", "googletagmanager.com",
    "cloudflare.com", "gravatar.com", "patreon.com", "buymeacoffee.com",
)

# An apply endpoint on the aggregator's own domain. These were being
# rejected wholesale, and they are how most aggregators work: the click is
# routed through them so it can be counted, then redirected to the
# employer. Excluding same-host links made the commonest pattern invisible,
# which is most of why the first run resolved only one listing in seven.
_APPLY_ENDPOINT = re.compile(r"/(apply|redirect|out|go|track|click|l)(/|\?|$)", re.I)

_APPLY_WORDS = re.compile(r"\b(apply|application|submit|careers?)\b", re.I)
_CAREERS_PATH = re.compile(r"/(careers?|jobs?|vacanc|opening|apply|positions?)\b", re.I)

# Pages that talk *about* applying rather than being an application. A
# footer advert for a "job-application-kanban" template scored as high as a
# Greenhouse form, because the word is right there in the path, and fifteen
# unrelated jobs resolved to the same template page.
_NOT_AN_APPLICATION = re.compile(
    r"/(templates?|blog|pricing|resources?|guides?|examples?|articles?|"
    r"pages?|tools?|features?|about|login|signup|register|pricing)(/|$)",
    re.I,
)


def from_feed(raw: dict) -> str | None:
    """The apply link a feed record already carries, if it carries one.

    Free and exact. RemoteOK publishes this and it was being thrown away.
    """
    for field in FEED_FIELDS:
        value = (raw.get(field) or "").strip() if isinstance(raw.get(field), str) else ""
        if value.startswith(("http://", "https://")):
            return value
    return None


def is_own_host(url: str, page_host: str) -> bool:
    host = _host(url)
    return bool(host) and (host == page_host or host.endswith("." + page_host))


def is_about_applying_not_an_application(url: str) -> bool:
    """A page about applying is not a place to apply."""
    try:
        return bool(_NOT_AN_APPLICATION.search(urlparse(url).path or ""))
    except ValueError:
        return False


def _usable(url: str, page_host: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    if not _host(url):
        return False
    if any(bad in url.lower() for bad in NEVER):
        return False
    if is_about_applying_not_an_application(url):
        return False
    if is_own_host(url, page_host):
        # Only an apply endpoint, which redirects off the site. Anything
        # else on the aggregator's own domain is its navigation.
        return bool(_APPLY_ENDPOINT.search(urlparse(url).path or ""))
    return True


def _score(url: str, text: str) -> int:
    """How much this looks like the way in to an application.

    Scored rather than matched so the best candidate on a page wins, instead
    of the first one that happens to contain the word "jobs".
    """
    score = 0
    if _APPLY_ENDPOINT.search(urlparse(url).path or ""):
        score += 6  # a link whose path is literally /apply
    if _matches(_host(url), ATS_HOSTS):
        score += 10  # an applicant-tracking host is as close to certain as this gets
    if _APPLY_WORDS.search(text or ""):
        score += 4
    if _CAREERS_PATH.search(urlparse(url).path or ""):
        score += 2
    if (text or "").strip().lower() in {"apply", "apply now", "apply for this position"}:
        score += 3
    return score


def candidates(page_html: str, page_url: str) -> list[tuple[int, str, str]]:
    """Every link on the page that could be an application, best first.

    Exposed so the working can be shown. A classifier nobody can inspect is
    one nobody should trust, and the first run of this resolved one listing
    in seven without saying why.
    """
    if not page_html:
        return []
    try:
        tree = lxml_html.fromstring(page_html)
    except Exception:
        logger.debug("Could not parse %s", page_url)
        return []

    page_host = _host(page_url)
    found: list[tuple[int, str, str]] = []
    for anchor in tree.xpath("//a[@href]"):
        href = urljoin(page_url, (anchor.get("href") or "").strip())
        if not _usable(href, page_host):
            continue
        text = " ".join(anchor.itertext()).strip()
        score = _score(href, text)
        if score:
            found.append((score, href, text[:60]))
    return sorted(found, key=lambda c: -c[0])


def from_page(page_html: str, page_url: str, *, minimum: int = 4) -> str | None:
    """The apply link on an aggregator's page, or nothing.

    `minimum` is the confidence floor. Below it this returns None and the
    listing keeps pointing where it did: a wrong apply link is worse than no
    apply link, because it sends a real application into the void and the
    person believes it arrived.
    """
    best = candidates(page_html, page_url)
    if best and best[0][0] >= minimum:
        return best[0][1]
    return None
