"""Reading job-alert emails without a model.

A model was the wrong tool here, and it was the last thing in the product
costing money on a schedule: one Haiku call per alert email, every morning,
whether or not a single person had signed up. Scoring and CV parsing are now
behind payment, so this was the entire remaining recurring bill.

These emails are not prose. LinkedIn, Indeed, Glassdoor and Jobberman all
send generated HTML from a template, and every listing in one is an anchor
whose href matches that board's job-URL shape and whose text is the job
title. That is a parsing problem with a right answer, not a judgement call —
and a regex does it for nothing, in a millisecond, and the same way every
time. The model was being paid to re-derive a fixed template daily, and it
still got it wrong: runs that read nine messages and extracted nothing.

URLs are canonicalised, which also fixes a bug the model path had. Alert
links carry per-send tracking parameters, so the same job arrives with a
different URL every morning — and source_url is the dedupe key, so the same
listing was being inserted again each day.
"""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlparse, unquote

from app.schemas.ai import ExtractedJobPosting

# A link to an actual posting, per board. Anything else in the mail — the
# unsubscribe footer, the "see all jobs" button, a logo — does not match, so
# the footer never becomes a job.
JOB_LINK_PATTERNS: dict[str, re.Pattern] = {
    "linkedin": re.compile(r"linkedin\.com/(?:comm/)?jobs/view/", re.I),
    "indeed": re.compile(r"indeed\.com/(?:rc/clk|viewjob|pagead/clk|job/)", re.I),
    "glassdoor": re.compile(r"glassdoor\.[a-z.]+/(?:job-listing|partner/jobListing)", re.I),
    "jobberman": re.compile(r"jobberman\.com/(?:listings|job)/", re.I),
    "myjobmag": re.compile(r"myjobmag\.com/job/", re.I),
    "hotnigerianjobs": re.compile(r"hotnigerianjobs\.com/", re.I),
    "jobzilla": re.compile(r"jobzilla\.ng/job", re.I),
    "ngcareers": re.compile(r"ngcareers\.com/job", re.I),
    "brightermonday": re.compile(r"brightermonday\.co\.[a-z]{2}/(?:listings|job)/", re.I),
    "ziprecruiter": re.compile(r"ziprecruiter\.com/(?:c|jobs|clk)/", re.I),
    "reed": re.compile(r"reed\.co\.uk/jobs/", re.I),
    "totaljobs": re.compile(r"totaljobs\.com/job/", re.I),
    "bayt": re.compile(r"bayt\.com/en/[a-z-]+/jobs/", re.I),
}

_ANY_JOB_LINK = re.compile("|".join(p.pattern for p in JOB_LINK_PATTERNS.values()), re.I)

# Wrappers that carry the real destination in a query parameter. Unwrapped so
# the stored URL is the posting rather than a tracker that expires.
_REDIRECT_PARAMS = ("url", "u", "r", "redirect", "target", "destination")

_WHITESPACE = re.compile(r"\s+")

# Tags that end an anchor's text in practice. Bulk mail leaves <a> unclosed
# constantly, and without this the next block's text joins the title:
# "<a>A Role<div>Acme" became the title "A RoleAcme". <span>, <img> and <br>
# are left out on purpose — those genuinely sit inside a link.
_BLOCK_TAGS = frozenset(
    "div p table tr td th li ul ol h1 h2 h3 h4 h5 h6 body section article footer".split()
)

# "₦600,000 - ₦900,000 a month", "$120k", "£45,000 per annum". Deliberately
# demands a currency marker: a bare number in an alert is a job count or a
# distance far more often than it is pay.
_SALARY = re.compile(
    r"(?:[₦$£€]|\b(?:NGN|USD|GBP|EUR|KES|GHS|ZAR|AED)\b)\s?[\d,.]+\s?[kKmM]?"
    r"(?:\s*(?:-|–|to)\s*(?:[₦$£€]|\b(?:NGN|USD|GBP|EUR|KES|GHS|ZAR|AED)\b)?\s?[\d,.]+\s?[kKmM]?)?"
    r"(?:\s*(?:per|a|/)\s*(?:year|annum|month|week|day|hour|yr|mo|hr))?",
    re.I,
)

# Words that mark a link as navigation rather than a listing, when a board
# points one of those at a job URL.
_NOT_A_TITLE = re.compile(
    r"^(?:view|see|apply|more|all|show|browse|unsubscribe|click|here|read)\b|^\W*$", re.I
)


def _clean(text: str | None) -> str:
    return _WHITESPACE.sub(" ", (text or "").replace("\u200c", "").replace("\xa0", " ")).strip()


def canonical_job_url(url: str) -> str:
    """The stable identity of a posting, with the tracking taken off.

    Alert links carry per-send parameters, so the same job arrives under a
    different URL every morning — and source_url is what dedupes, so the same
    listing was being stored again daily. LinkedIn and Indeed keep the one
    parameter that identifies the posting; everywhere else the path alone is
    the identity.
    """
    url = (url or "").strip()
    if not url:
        return url

    parsed = urlparse(url)
    query = parse_qs(parsed.query)

    # A wrapper around the real link: follow it before anything else.
    for name in _REDIRECT_PARAMS:
        value = (query.get(name) or [""])[0]
        if value.startswith(("http://", "https://")) and _ANY_JOB_LINK.search(unquote(value)):
            return canonical_job_url(unquote(value))

    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/")

    if "linkedin.com" in host:
        match = re.search(r"/jobs/view/(\d+)", path)
        if match:
            return f"https://www.linkedin.com/jobs/view/{match.group(1)}"
    if "indeed.com" in host:
        jk = (query.get("jk") or [""])[0]
        if jk:
            return f"https://www.indeed.com/viewjob?jk={jk}"

    return f"{parsed.scheme or 'https'}://{host}{path}"


def _title_from_url(url: str) -> str:
    """A title from the slug, for a link whose anchor text is an image.

    "/listings/senior-backend-engineer-abc123" is a worse title than the
    anchor text and a far better one than nothing.
    """
    slug = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
    slug = re.sub(r"-?[0-9a-f]{6,}$", "", slug)  # the id on the end
    words = [w for w in re.split(r"[-_]+", slug) if w and not w.isdigit()]
    return " ".join(w.capitalize() for w in words[:12])


class _JobLinks(HTMLParser):
    """Anchors pointing at postings, with the text inside and after each.

    The text after a link is where a board puts the company and the
    location, so it is collected up to the next link. HTMLParser reports an
    end tag without saying which start it closes, so where the anchor ends
    is tracked here rather than inferred.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict] = []
        self._href: str | None = None
        self._inside: list[str] = []
        self._after: list[str] = []
        self._anchor_closed = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag in _BLOCK_TAGS and self._href is not None and self._inside:
            self._anchor_closed = True
            return
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        self._finish()
        # Unquoted first: a wrapper carries the real link percent-encoded in
        # a query parameter, so the pattern never sees it otherwise.
        if _ANY_JOB_LINK.search(unquote(href)):
            self._href = href
            self._inside, self._after = [], []
            self._anchor_closed = False

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag == "a" and self._href is not None:
            self._anchor_closed = True

    def handle_data(self, data):
        if self._skip or self._href is None:
            return
        (self._after if self._anchor_closed else self._inside).append(data)

    def _finish(self) -> None:
        if self._href is None:
            return
        self.links.append({
            "href": self._href,
            "text": _clean("".join(self._inside)),
            "after": _clean("".join(self._after)),
        })
        self._href = None

    def close(self):
        super().close()
        self._finish()


# A company's legal tail, which is not a city.
_LEGAL_SUFFIX = re.compile(r"^(?:inc|inc\.|ltd|ltd\.|llc|llp|plc|gmbh|bv|nv|sa|ag|co|co\.|corp|corp\.)$", re.I)

_AT_LINE = re.compile(r"^(?P<title>.{3,120}?)\s+at\s+(?P<company>.{2,80}?)(?:\s*[-–—]\s*(?P<location>.{2,80}))?$", re.I)


def _company_and_location(after: str) -> tuple[str | None, str | None]:
    """Read "Company · Lagos, Nigeria" out of the text following a link.

    Boards separate the two with a bullet, a dash, a pipe or a line break,
    and which one is not worth a model call to find out — all of them are
    tried and the first that splits cleanly wins.
    """
    chunk = after.split("  ")[0].strip(" ·|-–—")
    if not chunk:
        return None, None
    for separator in ("·", "•", "|", " - ", " – ", " — ", ","):
        if separator in chunk:
            left, _, right = chunk.partition(separator)
            left, right = left.strip(), right.strip()
            if left and right and len(left) < 80:
                return left[:120], right[:120]
    return chunk[:120] or None, None


def extract(body: str, provider: str | None = None) -> list[ExtractedJobPosting]:
    """Every posting this email links to, read from its own markup.

    Returns an empty list when the mail is not a recognisable alert, which
    the caller reads as "nothing found" rather than as a failure — there is
    no cost to having tried.
    """
    if not body:
        return []

    parser = _JobLinks()
    try:
        parser.feed(body)
        parser.close()
    except Exception:  # malformed markup is normal in bulk mail
        pass

    postings: list[ExtractedJobPosting] = []
    seen: set[str] = set()

    for link in parser.links:
        url = canonical_job_url(link["href"])
        if not url or url in seen:
            continue

        title = link["text"]
        if not title or _NOT_A_TITLE.match(title) or len(title) < 3:
            title = _title_from_url(url)
        if not title or len(title) < 3:
            continue

        # The pay is cut out of the text before the company and location are
        # read from it, or "Abuja, Nigeria ₦600,000 a month" becomes the
        # location and no salary filter ever matches it.
        after = link["after"]
        salary = _SALARY.search(after)
        if salary:
            after = _clean(after.replace(salary.group(0), " "))
        company, location = _company_and_location(after)

        seen.add(url)
        postings.append(ExtractedJobPosting(
            title=title[:200],
            company=company or "Unknown",
            url=url,
            location=location,
            salary=_clean(salary.group(0)) if salary else None,
        ))

    if postings:
        return postings
    return _extract_plain(body)


def _extract_plain(text: str) -> list[ExtractedJobPosting]:
    """The plain-text part, for alerts that send no HTML.

    One listing per line, in the shape every board writes it:
    "Growth Marketer at Shopify - Toronto, ON".
    """
    postings = []
    seen = set()
    for line in (text or "").splitlines():
        line = _clean(line)
        match = _AT_LINE.match(line)
        if not match:
            continue
        title = match.group("title").strip()
        company = (match.group("company") or "").strip()
        location = (match.group("location") or "").strip()
        # "Head of Growth at Paystack, Lagos" — the comma form is as common as
        # the dash one. Not split when the tail looks like part of a legal
        # name, or "Acme, Inc." loses half its company.
        if not location and "," in company:
            head, _, tail = company.rpartition(",")
            tail = tail.strip()
            if head.strip() and 0 < len(tail) <= 40 and not _LEGAL_SUFFIX.match(tail):
                company, location = head.strip(), tail
        if len(title) < 3 or not company:
            continue
        key = f"{title.lower()}|{company.lower()}"
        if key in seen:
            continue
        seen.add(key)
        postings.append(ExtractedJobPosting(
            title=title[:200],
            company=company[:120],
            url=None,  # the caller builds a stable search URL from the title
            location=location or None,
        ))
    return postings
