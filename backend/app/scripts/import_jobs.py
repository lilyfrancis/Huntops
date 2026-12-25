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


def main() -> int:
    parser = argparse.ArgumentParser(description="Import job listings from a CSV.")
    parser.add_argument("path", help="Path to the CSV file.")
    parser.add_argument("--market", default=None, help="Market for rows that do not name one.")
    parser.add_argument("--dry-run", action="store_true", help="Report what would happen and stop.")
    args = parser.parse_args()

    raw = Path(args.path).read_bytes()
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
