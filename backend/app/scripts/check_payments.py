"""Whether a payment reached this server, and what it did.

    python -m app.scripts.check_payments
    python -m app.scripts.check_payments --reference T123456789

Somebody pays, their credits do not move, and the question is always the
same: did Paystack call us at all? Twice now that has been unanswerable from
this side, because a parked domain returns 200 and Paystack marks the
delivery successful and never retries — which looks exactly like a webhook
that was never sent.

No credit, no network, no writes.
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone

from app.db.base import SessionLocal
from app.models.credit_ledger import CreditLedgerEntry
from app.models.webhook_receipt import WebhookReceipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", help="A Paystack transaction reference to look up.")
    parser.add_argument("--days", type=int, default=7, help="How far back to summarise.")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.reference:
            return _one(db, args.reference)
        return _summary(db, args.days)
    finally:
        db.close()


def _one(db, reference: str) -> int:
    print(f"\nReference {reference}\n" + "-" * 60)
    receipts = (
        db.query(WebhookReceipt)
        .filter(WebhookReceipt.reference == reference)
        .order_by(WebhookReceipt.received_at)
        .all()
    )
    if not receipts:
        print("Paystack never delivered anything for this reference.")
        print()
        print("The money was taken and this server was never told. Check the")
        print("webhook URL in Paystack: Settings, API Keys & Webhooks. It must")
        print("be the domain this server actually serves. A webhook pointing at")
        print("an old domain still returns 200 from whatever answers there, so")
        print("Paystack records the delivery as successful and never retries.")
    for r in receipts:
        state = (
            "handled" if r.handled
            else "signature rejected" if not r.signature_ok
            else "received but nothing happened"
        )
        print(f"{r.received_at:%Y-%m-%d %H:%M}  {r.event:<22} {state}")
        if r.note:
            print(f"{'':20}{r.note}")

    grants = (
        db.query(CreditLedgerEntry)
        .filter(CreditLedgerEntry.action.like(f"%{reference}%"))
        .all()
    )
    print()
    if grants:
        for g in grants:
            print(f"granted {g.amount:+} credits to user {g.user_id} ({g.action})")
    else:
        print("Nothing was granted for this reference.")
    return 0


def _summary(db, days: int) -> int:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (
        db.query(WebhookReceipt)
        .filter(WebhookReceipt.received_at >= since)
        .order_by(WebhookReceipt.received_at.desc())
        .limit(40)
        .all()
    )
    ever = db.query(WebhookReceipt.id).first()

    print(f"\nPayment webhooks, last {days} day(s)\n" + "-" * 72)
    if not rows:
        if not ever:
            print("This server has never received a payment webhook.")
            print()
            print("If anybody has paid, the webhook URL in Paystack is not")
            print("pointing here. Settings, API Keys & Webhooks — it must be")
            print("https://<the domain this serves>/api/billing/webhook.")
        else:
            print(f"None in the last {days} days, though some arrived before that.")
        return 0

    for r in rows:
        state = (
            "handled" if r.handled
            else "BAD SIGNATURE" if not r.signature_ok
            else "nothing happened"
        )
        print(f"{r.received_at:%Y-%m-%d %H:%M}  {r.event:<22} {state:<18} {r.reference or ''}")

    bad = [r for r in rows if not r.signature_ok]
    if bad:
        print()
        print(f"{len(bad)} delivery(s) failed the signature check. That is the wrong")
        print("PAYSTACK_SECRET_KEY for this account — test key against live")
        print("payments, usually — or something other than Paystack posting here.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
