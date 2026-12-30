"""Loading a batch of jobs from a spreadsheet.

The alert mailboxes are a trickle: one model call per email, a handful of
listings in each, arriving on the boards' schedule rather than ours. That is
fine as a supplement and hopeless as a way to stock a market from empty —
the Nigerian pool stood at nineteen jobs against nine thousand from the
global boards, which is not a filtering problem and no filter will fix it.

This is the way to put real listings in today, from a CSV someone exports or
assembles by hand, while a proper fetcher for each board is built.

Everything goes through aggregation.normalize_common, so an imported row
gets exactly the same treatment as one from a board API: the same salary
parsing, the same lane inference, the same geography that the eligibility
filter reads. An import that took a different path would produce jobs that
behave differently from every other job in the pool, which is the kind of
difference nobody remembers a month later.
"""

import csv
import re
import io
import logging

from sqlalchemy.orm import Session

from app.models.enums import JobLane
from app.models.job import Job
from app.services import aggregation
from app.services.markets import resolve_market

logger = logging.getLogger(__name__)

# Only two are genuinely required. A listing with no title is not a listing,
# and the URL is both how somebody applies and how we recognise the same job
# arriving twice.
REQUIRED = ("title", "url")
KNOWN = REQUIRED + ("company", "location", "salary", "description", "market", "lane", "remote")

MAX_ROWS = 2000


class ImportError_(Exception):
    """The file itself is unusable, as opposed to a row inside it."""


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y", "remote"}


def parse_csv(raw: bytes) -> list[dict]:
    """Rows from an uploaded file, with the header normalised.

    Tolerant about the header: spreadsheets arrive with "Job Title" and
    "JOB TITLE" and " url ", and refusing those sends somebody back to
    reformat a file that was perfectly readable.
    """
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("latin-1")
        except Exception as e:
            raise ImportError_(f"Could not read the file as text: {e}")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ImportError_("The file has no header row.")

    mapping = {}
    for name in reader.fieldnames:
        key = (name or "").strip().lower().replace(" ", "_")
        if key in ("job_title", "role"):
            key = "title"
        elif key in ("company_name", "employer"):
            key = "company"
        elif key in ("link", "job_url", "apply_url"):
            key = "url"
        elif key in ("landing_slug", "advertised_as"):
            key = "slug"
        elif key in ("salary_range", "pay"):
            key = "salary"
        mapping[name] = key

    missing = [c for c in REQUIRED if c not in mapping.values()]
    if missing:
        raise ImportError_(
            f"The file needs a column for {' and '.join(missing)}. "
            f"Found: {', '.join(sorted(set(mapping.values())))}."
        )

    rows = []
    for row in reader:
        rows.append({mapping[k]: (v or "").strip() for k, v in row.items() if k in mapping})
        if len(rows) > MAX_ROWS:
            raise ImportError_(f"At most {MAX_ROWS} rows per file.")
    return rows


def import_rows(db: Session, rows: list[dict], *, default_market: str | None = None) -> dict:
    """Insert what is usable and say precisely what was not.

    A row that cannot be used is reported with its line number and the
    reason, rather than dropped. A silent import that says "imported 340 of
    500" and nothing else leaves somebody to diff two spreadsheets by hand.
    """
    created, duplicates = 0, 0
    rejected: list[dict] = []
    seen: set[str] = set()
    markets = [m for m in {default_market} if m]

    for index, row in enumerate(rows, start=2):  # row 1 is the header
        title, url = row.get("title", ""), row.get("url", "")
        if not title or not url:
            rejected.append({"row": index, "reason": "needs both a title and a URL"})
            continue
        if not url.lower().startswith(("http://", "https://")):
            rejected.append({"row": index, "reason": f"not a URL: {url[:60]}"})
            continue

        normalized = aggregation.normalize_common(
            title=title,
            company=row.get("company") or None,
            url=url,
            location=row.get("location") or default_market or "Not specified",
            description=row.get("description") or f"Imported listing for {title}.",
            requirements=[],
            salary_range=row.get("salary") or None,
            source="import",
            remote=True if _truthy(row.get("remote")) else None,
        )
        if normalized is None:
            rejected.append({"row": index, "reason": "could not be read"})
            continue

        if url in seen:
            duplicates += 1
            continue
        seen.add(url)
        if db.query(Job.id).filter(Job.source_url == url).first():
            duplicates += 1
            continue

        # The listing's own location wins, exactly as it does for the email
        # bridge; the column, or the form's default, is the fallback.
        # The lane column was documented and then ignored, so an import that
        # named its own job family silently got the guess instead.
        # The name the landing page knows this job by, imported with it
        # rather than set by hand afterwards: an advert and its listing
        # arriving in one file is one chance to get them matched, not two.
        slug = (row.get("slug") or "").strip().lower() or None
        if slug:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,79}", slug):
                rejected.append({"row": index, "reason": f"not a usable slug: {slug[:40]}"})
                continue
            taken = db.query(Job.id).filter(Job.slug == slug).first()
            if taken:
                rejected.append({
                    "row": index,
                    "reason": f"'{slug}' already points at another job",
                })
                continue
            normalized["slug"] = slug

        lane = (row.get("lane") or "").strip().lower()
        if lane:
            try:
                normalized["lane"] = JobLane(lane)
            except ValueError:
                rejected.append({"row": index, "reason": f"unknown lane: {lane}"})
                continue

        stated = row.get("market") or default_market
        normalized["market"] = resolve_market(normalized["location"], markets) or stated or None
        db.add(Job(**normalized))
        created += 1

    db.commit()
    summary = {
        "created": created,
        "duplicates": duplicates,
        "rejected": len(rejected),
        "rejected_rows": rejected[:25],
    }
    logger.info("Job import: %s", {k: v for k, v in summary.items() if k != "rejected_rows"})
    return summary
