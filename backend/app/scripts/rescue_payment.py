"""Grant a payment Paystack took but never told us about.

    python -m app.scripts.rescue_payment T123456789

For money already taken while the webhook was pointing at the wrong place.
Asks Paystack what the reference was, finds the account from their record,
and grants it through exactly the same path the webhook would have — so a
payment rescued here and then delivered by webhook later is granted once.
"""

import argparse
import sys

from app.db.base import SessionLocal
from app.models.user import User
from app.services import billing, paystack


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", help="The Paystack transaction reference.")
    parser.add_argument("--dry-run", action="store_true", help="Report, grant nothing.")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        # The transaction itself: _request already unwraps Paystack's "data"
        # envelope and raises on a failed call.
        data = paystack.verify_transaction(args.reference)
        status = (data.get("status") or "?").lower()
        email = ((data.get("customer") or {}).get("email") or "").strip().lower()
        amount = (data.get("amount") or 0) / 100
        currency = data.get("currency") or ""

        print(f"\nPaystack says: {status}, {currency} {amount:,.0f}, paid by {email or '(no email)'}")
        if status != "success":
            print(f"Not a completed payment ({status}). Nothing to grant.")
            if status == "?":
                print("Paystack returned a transaction with no status, which")
                print("should not happen. Check the reference is from this")
                print("account and that PAYSTACK_SECRET_KEY is the live key.")
            return 1

        user = db.query(User).filter(User.email == email).first() if email else None
        if user is None:
            print(f"No account here with the address {email}.")
            print("Paystack has the payment; we have no one to credit it to.")
            return 1

        print(f"Account: {user.email}, {user.ai_credits} credits, {user.subscription_tier.value}")
        if args.dry_run:
            print("\nDry run — nothing granted.")
            return 0

        before = user.ai_credits
        billing.process_webhook_event(db, {"event": "charge.success", "data": data})
        db.refresh(user)
        granted = user.ai_credits - before
        print(
            f"\nGranted {granted} credits. Now {user.ai_credits}, {user.subscription_tier.value}."
            if granted or user.subscription_tier.value != "free"
            else "\nNothing granted — this payment was already credited."
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
