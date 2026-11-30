"""Who the paid model runs for.

Every AI call this product makes costs real money on one provider account,
and until now a free account cost exactly as much as a paying one: a model
read of their CV on signup, forty job scores every time they opened Matches,
and forty more every morning in the digest — repeating for as long as the
account existed, whether or not anybody ever paid anything.

That is the wrong way round for a business with no revenue yet. A free
signup now costs nothing at the provider: their CV is read by term overlap
and their jobs are scored the same way, locally, which is a real ranking
computed from their own CV (see services/local_matching). Paying turns the
model on for them.

The alert mailboxes are deliberately not covered here. Reading a job-alert
email costs one call per *email*, not per user, and it fills the pool
everybody sees — so it does not grow with signups and is not a per-user cost
to gate.
"""

from sqlalchemy.orm import Session

from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import SubscriptionTier
from app.models.user import User

# The grant every new account gets for free. A ledger row for it is not
# evidence of a payment, which is the whole reason this constant is named
# here rather than matched as a bare string below.
SIGNUP_BONUS_ACTION = "signup_bonus"


def has_paid(db: Session, user: User) -> bool:
    """Whether this account has ever actually paid us anything.

    Three ways, because there are three ways money arrives:

    A tier above free is a live subscription — set only by a Paystack charge
    webhook, never by starting a checkout.

    A credit grant that is not the signup bonus is a one-off credit pack.
    Someone who buys credits without subscribing has paid, and reading the
    ledger is the only record that says so.

    `unlimited_credits` is the operator's own accounts, which never pay and
    must never be degraded.

    Deliberately NOT `paystack_customer_code`: that is set when a checkout is
    *opened*, so abandoning the payment page would have bought the model for
    nothing.
    """
    if user.unlimited_credits:
        return True
    if user.subscription_tier != SubscriptionTier.free:
        return True
    return (
        db.query(CreditLedgerEntry.id)
        .filter(
            CreditLedgerEntry.user_id == user.id,
            CreditLedgerEntry.amount > 0,
            CreditLedgerEntry.action != SIGNUP_BONUS_ACTION,
        )
        .first()
        is not None
    )
