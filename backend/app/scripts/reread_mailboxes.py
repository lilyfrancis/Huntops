"""Read the alert mail that arrived while extraction was broken.

Seven hundred and eighteen messages sat in one live mailbox, read and
producing nothing, because the parser was being handed the plain-text half
of each email and the links are in the other half. Those messages are still
in the inbox. Nothing about them has changed except that they can now be
read — so the single largest piece of supply available is mail already
received.

    python -m app.scripts.reread_mailboxes --dry-run
    python -m app.scripts.reread_mailboxes
    python -m app.scripts.reread_mailboxes --mailbox alerts@huntops.site

This rewinds each mailbox's UID cursor to the beginning and walks forward
in batches, oldest first, until there is nothing left. Costs nothing at the
provider: the parser makes no model call, and the model fallback is off.

Safe to interrupt and safe to repeat. Jobs dedupe on source_url, so a
listing already in the pool is counted and skipped rather than added twice;
and if it stops halfway the cursor simply resumes from there, which is where
the ordinary daily sync would pick up anyway.
"""

import argparse
import logging

from app.db.base import SessionLocal
from app.models.alert_mailbox import AlertMailbox
from app.services.alert_mailboxes import sync_mailbox

# Warnings and worse only. Reading a thousand emails logs a line per email
# at INFO, which buries the batch totals under thousands of lines of scroll
# — and the totals are the entire reason for running this. Anything that
# actually went wrong still prints.
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

# A ceiling on batches per mailbox, so a mailbox with years of history
# cannot run all night unattended. Each batch is up to MAX_MESSAGES_PER_SYNC.
MAX_BATCHES = 40


def reread(address: str | None = None, dry_run: bool = False) -> dict:
    db = SessionLocal()
    totals = {"mailboxes": 0, "read": 0, "found": 0, "added": 0}
    try:
        query = db.query(AlertMailbox).filter(AlertMailbox.is_active.is_(True))
        if address:
            query = query.filter(AlertMailbox.email_address == address)
        boxes = query.all()

        if not boxes:
            print("No active mailbox matched." if address else "No active mailboxes.")
            return totals

        for box in boxes:
            if dry_run:
                print(f"  {box.email_address}: cursor at UID {box.last_seen_uid}, "
                      f"would rewind to the start and walk forward.")
                continue

            print(f"\n  {box.email_address} ({box.market})")
            # Rewound to 0 rather than cleared to null: null falls back to a
            # date window a few days wide, which is the opposite of what a
            # backfill wants. Zero keeps the UID path and asks for everything.
            box.last_seen_uid = 0
            db.commit()

            for batch in range(MAX_BATCHES):
                result = sync_mailbox(db, box, oldest_first=True)
                totals["read"] += result["fetched"]
                totals["found"] += result["extracted"]
                totals["added"] += result["inserted"]
                print(f"    batch {batch + 1}: read={result['fetched']:<4} "
                      f"found={result['extracted']:<4} added={result['inserted']}")
                if result["fetched"] == 0:
                    break
                if result["status"] != "success":
                    print(f"    stopped: {str(result.get('error'))[:200]}")
                    break
            else:
                print(f"    stopped at the {MAX_BATCHES}-batch ceiling; run it again "
                      f"to continue from here.")
            totals["mailboxes"] += 1

        if not dry_run:
            print(f"\n  {totals['added']} job(s) added from {totals['read']} message(s) "
                  f"across {totals['mailboxes']} mailbox(es).")
        return totals
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Re-read alert mail already received.")
    parser.add_argument("--mailbox", default=None, help="Only this address.")
    parser.add_argument("--dry-run", action="store_true", help="Say what would happen and stop.")
    args = parser.parse_args()
    reread(address=args.mailbox, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
