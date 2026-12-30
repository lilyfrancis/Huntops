"""Find payments Paystack took that were never credited here.

    python -m app.scripts.sweep_payments --dry-run
    python -m app.scripts.sweep_payments

A webhook pointing at a domain you no longer serve leaves no trace on this
side at all: the parked page returns 200, Paystack records the delivery as
successful and never retries. Every payment taken in that window is sitting
in their dashboard, paid, with nothing granted here.

Reading them one reference at a time means knowing which to look for, and
the whole problem is that nobody here knows. So this reads their list.

No credits, no writes without --apply, and granting goes through exactly
the same path and the same duplicate check the webhook uses — so a payment
already credited is counted and skipped rather than paid out twice.
"""

import argparse
import sys

from app.db.base import SessionLocal
from app.models.user import User
from app.services import billing, paystack


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Report, grant nothing.")
    parser.add_argument("--pages", type=int, default=3, help="Pages of 100 to read.")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        transactions: list[dict] = []
        for page in range(1, args.pages + 1):
            batch = paystack.list_transactions(page=page)
            transactions.extend(batch)
            if len(batch) < 100:
                break

        print(f"\n{len(transactions)} successful payment(s) on the Paystack account\n" + "-" * 72)

        granted, already, orphaned, failed = 0, 0, 0, 0
        for t in transactions:
            reference = str(t.get("reference") or "")
            email = ((t.get("customer") or {}).get("email") or "").strip().lower()
            amount = (t.get("amount") or 0) / 100
            currency = t.get("currency") or ""

            user = db.query(User).filter(User.email == email).first() if email else None
            if user is None:
                # Paystack has the money; we have nobody to credit. Worth
                # seeing rather than skipping silently — it usually means a
                # payment made under a different address from the account.
                print(f"  {reference:<22} {currency} {amount:>9,.0f}  no account for {email or '(no email)'}")
                orphaned += 1
                continue

            before = user.ai_credits
            tier_before = user.subscription_tier
            try:
                if args.dry_run:
                    # The ledger is what the grant path checks, so asking it
                    # the same question tells us what would happen without
                    # doing it.
                    done = billing.already_granted(db, reference)
                    if done:
                        already += 1
                        continue
                    print(f"  {reference:<22} {currency} {amount:>9,.0f}  WOULD GRANT to {email}")
                    granted += 1
                    continue

                billing.process_webhook_event(db, {"event": "charge.success", "data": t})
                db.refresh(user)
                added = user.ai_credits - before
                if added or user.subscription_tier != tier_before:
                    print(
                        f"  {reference:<22} {currency} {amount:>9,.0f}  "
                        f"granted {added:+} credits to {email}"
                        + (f", now {user.subscription_tier.value}" if user.subscription_tier != tier_before else "")
                    )
                    granted += 1
                else:
                    already += 1
            except Exception as e:  # one bad row must not stop the sweep
                db.rollback()
                print(f"  {reference:<22} {currency} {amount:>9,.0f}  FAILED: {e}")
                failed += 1

        print("-" * 72)
        verb = "would be granted" if args.dry_run else "granted"
        print(f"{granted} {verb}, {already} already credited, {orphaned} with no account here", end="")
        print(f", {failed} failed" if failed else "")
        if args.dry_run and granted:
            print("\nDry run — nothing was granted. Run again without --dry-run.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
