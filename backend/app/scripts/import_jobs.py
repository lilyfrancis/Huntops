"""Load listings from a CSV file on the server.

The same import the admin page does, without the browser. Useful when the
file is already on the box, when the import is scripted or repeated, and
when the page itself is in the way — which is how this came to exist: the
upload form sent its request without the file and answered "file: Field
required", and there was no second route to fall back on.

    python -m app.scripts.import_jobs /opt/huntops/jobs.csv --market Nigeria
    python -m app.scripts.import_jobs /opt/huntops/jobs.csv --dry-run

Title and URL are required per row; company, location, salary, description,
market, lane and remote are used when present. Rows go through the same
normalisation as every other source, so an imported job behaves exactly like
one from a board API.
"""

import argparse
import sys
from pathlib import Path

from app.db.base import SessionLocal
from app.services import job_import


def _check(db, rows) -> int:
    """Which of the file's listings are already here, and which are not.

    An advert points at a slug. If the listing behind it was never
    imported, the person who clicks is told the role has closed — which is
    a lie, and an expensive one when the click was paid for.
    """
    from app.models.job import Job

    wanted = {(r.get("slug") or "").strip(): (r.get("title") or "?") for r in rows}
    wanted.pop("", None)
    if not wanted:
        print("The file names no slugs, so there is nothing an advert could point at.")
        return 1

    here = {
        slug for (slug,) in db.query(Job.slug).filter(Job.slug.in_(wanted)).all()
    }
    missing = {s: t for s, t in wanted.items() if s not in here}

    print(f"\n{len(here)} of {len(wanted)} listing(s) are here\n" + "-" * 64)
    for slug, title in sorted(wanted.items()):
        mark = "here   " if slug in here else "MISSING"
        print(f"  {mark}  {slug:<28} {title[:30]}")

    if missing:
        print(f"\n{len(missing)} would show as closed to anyone who clicked the advert.")
        print("Run this again without --check to import them.")
        return 1
    print("\nEvery advertised listing is here.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Import job listings from a CSV.")
    parser.add_argument("path", help="Path to the CSV file.")
    parser.add_argument(
        "--check", action="store_true",
        help="Report which of the file's listings are already here, import nothing.",
    )
    parser.add_argument("--market", default=None, help="Market for rows that do not name one.")
    parser.add_argument("--dry-run", action="store_true", help="Report what would happen and stop.")
    args = parser.parse_args()

    path = Path(args.path)
    if not path.exists():
        # A bare name means the file that ships with the application. The
        # container has no copy of the repository, so a path that works on
        # the host is simply absent inside it, which is how every attempt
        # at this ended in a traceback about a file sitting right there.
        shipped = Path(__file__).resolve().parents[2] / "data" / path.name
        if shipped.exists():
            path = shipped
    raw = path.read_bytes()
    try:
        rows = job_import.parse_csv(raw)
    except job_import.ImportError_ as e:
        print(f"Could not read {args.path}: {e}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"{len(rows)} row(s) read. First: {rows[0] if rows else '(none)'}")
        print("Nothing was written (--dry-run).")
        return 0

    db = SessionLocal()
    try:
        if args.check:
            return _check(db, rows)
        summary = job_import.import_rows(db, rows, default_market=args.market)
    finally:
        db.close()

    print(
        f"{summary['created']} added, {summary['duplicates']} already here, "
        f"{summary['rejected']} rejected."
    )
    # Printed with line numbers, not counted: a bare total leaves somebody
    # diffing two spreadsheets by hand to find out which rows failed.
    for row in summary["rejected_rows"]:
        print(f"  row {row['row']}: {row['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
