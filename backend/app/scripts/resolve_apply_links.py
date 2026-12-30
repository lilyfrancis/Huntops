"""Find the link people actually apply through, one listing at a time.

    python -m app.scripts.resolve_apply_links --dry-run
    python -m app.scripts.resolve_apply_links --limit 500

Fetches an aggregator's page about a job and picks out the employer's
application link. No model call — the cost is time and politeness, not
credit.

Deliberately slow. These are small sites giving their listings away for
free, and hammering them to save ourselves an afternoon would be both rude
and the fastest way to get blocked out of the supply the whole product
rests on. One request at a time, a pause between each, and a cap per run so
a mistake costs a few hundred requests rather than thirty thousand.

Resumable and safe to re-run: every row is stamped when it is looked at,
whether or not a link was found, so a second run picks up where the first
stopped instead of starting over.
"""

import argparse
import logging
import sys
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import or_

from app.db.base import SessionLocal
from app.models.enums import JobStatus
from app.models.job import Job
from app.services.apply_links import candidates, from_page, is_own_host
from app.services.filing_routes import AGGREGATOR_BRANDS, AGGREGATOR_HOSTS, _brand, _host, _matches

logger = logging.getLogger(__name__)

# A generic client name. Not the user's address: identifying a business and
# the people in it to every site we read is not ours to do.
USER_AGENT = "JobQuickBot/1.0 (+https://jobquick.site)"

PAUSE_SECONDS = 1.5
TIMEOUT = 20.0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=300, help="Most listings this run.")
    parser.add_argument("--dry-run", action="store_true", help="Report, change nothing.")
    parser.add_argument("--pause", type=float, default=PAUSE_SECONDS, help="Seconds between requests.")
    parser.add_argument(
        "--retry-unresolved", action="store_true",
        help="Look again at listings that were read but yielded nothing.",
    )
    parser.add_argument(
        "--explain", metavar="URL",
        help="Read one page and show every candidate link and its score.",
    )
    args = parser.parse_args()

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}

    if args.explain:
        # Why a page resolved to nothing, rather than a guess at why.
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True, headers=headers) as client:
            resp = client.get(args.explain)
        print(f"\nHTTP {resp.status_code}, {len(resp.text):,} bytes from {resp.url}\n")
        rows = candidates(resp.text, str(resp.url))
        if not rows:
            print("No candidate links at all. Either the page is rendered in the")
            print("browser and arrives empty, or it was served something else.")
            return 0
        print(f"{'score':>5}  {'link':<66}  anchor text")
        for score, url, text in rows[:15]:
            print(f"{score:>5}  {url[:66]:<66}  {text}")
        print(f"\nFloor is 4. Best here: {rows[0][0]}.")
        return 0

    db = SessionLocal()
    found = missed = failed = 0
    try:
        # Normally only what has never been read. With --retry-unresolved,
        # also what was read and yielded nothing: when the classifier
        # changes, a stamp from the old one is a record of the old answer,
        # not a reason never to ask again. A listing that did resolve is
        # never re-read — the answer does not go stale.
        unread = (
            Job.apply_url_checked_at.is_(None)
            if not args.retry_unresolved
            else or_(Job.apply_url_checked_at.is_(None), Job.apply_url.is_(None))
        )
        rows = (
            db.query(Job)
            .filter(
                Job.status == JobStatus.active,
                unread,
                Job.source_url.isnot(None),
            )
            .order_by(Job.created_at.desc())
            .limit(args.limit)
            .all()
        )
        # Newest first: a stale listing nobody will apply to is not worth a
        # request, and the ones people are looking at today are the recent ones.

        todo = [
            j for j in rows
            if _matches(_host(j.source_url), AGGREGATOR_HOSTS)
            or _brand(_host(j.source_url), AGGREGATOR_BRANDS)
        ]
        skipped = len(rows) - len(todo)
        if not todo:
            print("Nothing to resolve. Every recent aggregator listing has been looked at.")
            return 0

        print(f"Reading {len(todo)} listing(s), {args.pause}s apart. {skipped} were not aggregators.\n")
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True, headers=headers) as client:
            for i, job in enumerate(todo, 1):
                try:
                    resp = client.get(job.source_url)
                    link = from_page(resp.text, str(resp.url)) if resp.status_code == 200 else None
                    if link and is_own_host(link, _host(str(resp.url))):
                        # An apply endpoint on the aggregator's own domain,
                        # which exists to count the click and bounce. Follow
                        # it; if it does not leave the site it was a page,
                        # not an application.
                        hop = client.get(link)
                        link = (
                            str(hop.url)
                            if not is_own_host(str(hop.url), _host(str(resp.url)))
                            else None
                        )
                        time.sleep(args.pause)
                except Exception as exc:
                    failed += 1
                    print(f"  {i:>4}/{len(todo)}  failed   {type(exc).__name__}  {job.source_url[:60]}")
                    link = None
                else:
                    if link:
                        found += 1
                        print(f"  {i:>4}/{len(todo)}  found    {link[:72]}")
                    else:
                        missed += 1
                        print(f"  {i:>4}/{len(todo)}  unsure   {job.source_url[:60]}")

                if not args.dry_run:
                    # Stamped either way. An unstamped miss would be re-read
                    # on every run for ever, which is the rudest possible
                    # version of this script.
                    job.apply_url = link or job.apply_url
                    job.apply_url_checked_at = datetime.now(timezone.utc)
                    db.commit()

                time.sleep(args.pause)

        total = found + missed + failed
        print(f"\n{found} of {total} resolved ({found / total:.0%}) · {missed} unsure · {failed} failed.")
        if args.dry_run:
            print("Dry run — nothing was written.")
        elif found:
            print("Re-run to continue; rows already read are skipped.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
