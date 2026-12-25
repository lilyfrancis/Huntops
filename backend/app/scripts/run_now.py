"""Run a scheduled job immediately, from the shell.

The daily jobs fire between 07:00 and 09:00 UTC. After downtime — or after
any change worth testing — waiting until morning to find out whether it
worked is a day per attempt, and the Admin buttons need a browser session
the person fixing a container usually does not have open.

    python -m app.scripts.run_now aggregate
    python -m app.scripts.run_now sync-mailboxes
    python -m app.scripts.run_now all

`aggregate` and `sync-mailboxes` are safe to repeat: both dedupe on
source_url, and a mailbox resumes from its stored UID, so a second run reads
nothing it has already read.

`digest` and `autopilot` are not listed. They send mail and act in somebody's
name, and a command that is easy to run twice should not be able to mail
every user twice. Those stay on the schedule, where running once a day is
the whole design.
"""

import argparse
import logging

from app.db.base import SessionLocal

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def _sync_mailboxes() -> None:
    """Read every mailbox and say what each one produced.

    The scheduled job logs "5 mailbox(es), 0 failed" and throws the counts
    away, which is exactly the wrong half: a mailbox that reads nine
    messages and finds nothing in them is a success by that measure, and
    that was the live failure for seven hundred messages running.
    """
    from app.services.alert_mailboxes import sync_all_mailboxes

    db = SessionLocal()
    try:
        results = sync_all_mailboxes(db)
    finally:
        db.close()

    for row in results:
        print(
            f"  {row['mailbox']:<34} {row['status']:<8} "
            f"read={row['fetched']:<4} found={row['extracted']:<4} added={row['inserted']}"
        )
        if row.get("error"):
            print(f"    {str(row['error'])[:300]}")
        if row["fetched"] and not row["extracted"]:
            print("    nothing recognised in it — see diagnose_feed for the senders skipped")

    print(
        f"\n  {sum(r['inserted'] for r in results)} new job(s) from "
        f"{sum(r['fetched'] for r in results)} message(s)."
    )


def _aggregate() -> None:
    """Fetch the job boards and say what each source gave."""
    from app.services.aggregation import ingest_all

    db = SessionLocal()
    try:
        summary = ingest_all(db)
    finally:
        db.close()

    for source, counts in summary.items():
        print(f"  {source:<18} {counts['status']:<8} "
              f"fetched={counts['fetched']:<5} inserted={counts['inserted']}")


JOBS = {
    "aggregate": ("board aggregation", _aggregate),
    "sync-mailboxes": ("alert mailbox sync", _sync_mailboxes),
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a scheduled job now.")
    parser.add_argument("job", choices=[*JOBS, "all"])
    args = parser.parse_args()

    names = list(JOBS) if args.job == "all" else [args.job]
    for name in names:
        label, run = JOBS[name]
        print(f"\n--- {label} ---")
        run()
    print("\nDone. Check the result with: python -m app.scripts.diagnose_feed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
