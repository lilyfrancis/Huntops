import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import as_utc, utcnow
from app.models.credit_ledger import CreditLedgerEntry
from app.models.user import User

logger = logging.getLogger(__name__)
settings = get_settings()

#: Written into the ledger when a balance lapses, so the drop is accounted
#: for rather than appearing as credits that went missing.
EXPIRY_ACTION = "credits_expired"


def validity_for(amount: int) -> int:
    """How many days a grant of this size stays usable.

    Bigger balances get longer, because the time needed to spend one scales
    with it. A flat window would make the largest pack the one most likely
    to lapse part-spent, which is the opposite of what a volume discount is
    meant to do.
    """
    if settings.CREDIT_VALIDITY_DAYS <= 0:
        return 0
    if amount >= settings.LARGE_CREDIT_PACK_FROM:
        return settings.CREDIT_VALIDITY_DAYS_LARGE
    return settings.CREDIT_VALIDITY_DAYS


def can_afford(user: User, cost: int) -> bool:
    """Whether this action may go ahead.

    Every caller asks through here rather than comparing `ai_credits`
    itself, so that an account exempt from charging is exempt everywhere.
    There were eight separate `user.ai_credits < COST` comparisons across
    the services and routers, and an exemption honoured by seven of them is
    not an exemption — it is a bug that only shows up on the eighth feature
    somebody tries.
    """
    return user.unlimited_credits or user.ai_credits >= cost


@dataclass(frozen=True)
class Purchase:
    """What a paid grant was for, as the processor reported it."""

    item: str
    amount: int | None = None
    currency: str | None = None


def _purchase_fields(purchase: "Purchase | None") -> dict:
    if purchase is None:
        return {}
    return {
        "purchase_item": purchase.item,
        "purchase_amount": purchase.amount,
        "purchase_currency": (purchase.currency or "").upper()[:3] or None,
    }


def adjust_credits(
    db: Session,
    user: User,
    action: str,
    amount: int,
    valid_days: int | None = None,
    purchase: "Purchase | None" = None,
) -> User:
    """Grant (amount > 0) or spend (amount < 0) credits, writing an audit row.

    Caller is responsible for the surrounding db.commit(). Raises ValueError
    if a spend would take the balance negative — check before calling for a
    friendlier error message where that matters.

    `valid_days` states how long what is being granted stays usable, and is
    asked for explicitly rather than guessed from the action string: the
    length differs between a plan's monthly allowance and a bought top-up,
    and sniffing it from a string is a rule nobody can see from the call
    site. It is ignored on a spend. Omitted, or zero, the grant does not
    move the balance's expiry — which is what a caller with nothing to say
    about validity should do, rather than silently shortening one.

    `purchase` says what was bought and what was paid, for the grants that
    are sales. It rides on the same row as the credits rather than in a
    second table, for the reason the webhook handlers already give for the
    replay check: one immutable record that cannot disagree with itself.
    """
    # An exempt account still gets a ledger row, at zero. The balance is not
    # the point of the ledger; knowing what the account did is, and a silent
    # return here would make those accounts invisible in any usage review.
    if user.unlimited_credits and amount < 0:
        db.add(
            CreditLedgerEntry(
                user_id=user.id, action=action, amount=0, balance_after=user.ai_credits,
                **_purchase_fields(purchase),
            )
        )
        return user

    new_balance = user.ai_credits + amount
    if new_balance < 0:
        raise ValueError("Insufficient credits")

    user.ai_credits = new_balance
    db.add(
        CreditLedgerEntry(
            user_id=user.id, action=action, amount=amount, balance_after=new_balance,
            **_purchase_fields(purchase),
        )
    )

    if amount > 0 and valid_days:
        extend_validity(user, valid_days)
    return user


def extend_validity(user: User, days: int) -> None:
    """Push this balance's expiry out, never in.

    Taking the later of the two means buying a small top-up shortly before
    a large balance lapses extends the lot — the airtime rule. It is
    deliberately generous: the alternative is a customer watching credits
    they paid for disappear days after paying again, which is the version
    of this that gets written about.
    """
    until = utcnow() + timedelta(days=days)
    current = as_utc(user.credits_expire_at) if user.credits_expire_at else None
    user.credits_expire_at = max(current, until) if current else until


def is_expired(user: User) -> bool:
    """Whether this balance has lapsed.

    A null date is not a lapsed balance — it is one that does not expire:
    accounts credited before expiry existed, who were told it never would.
    Nothing is taken from them retroactively.
    """
    if user.credits_expire_at is None or user.unlimited_credits:
        return False
    if user.ai_credits <= 0:
        return False
    return as_utc(user.credits_expire_at) <= utcnow()


def expire_if_due(db: Session, user: User) -> int:
    """Zero a lapsed balance. Returns how many credits lapsed.

    Written to the ledger as a spend rather than simply overwritten, because
    the ledger is what anybody looks at when a customer asks where their
    credits went, and "the number changed" is not an answer.
    """
    if not is_expired(user):
        return 0

    lapsed = user.ai_credits
    user.ai_credits = 0
    user.credits_expire_at = None
    db.add(CreditLedgerEntry(user_id=user.id, action=EXPIRY_ACTION, amount=-lapsed, balance_after=0))
    db.commit()
    logger.info("Expired %d credit(s) for user=%s", lapsed, user.id)
    return lapsed


def expire_all_due(db: Session) -> int:
    """Sweep every lapsed balance. Returns how many accounts were zeroed.

    The request path catches anyone still using the product. This is for
    everyone else, whose balance would otherwise still be counted as live
    and still be spendable the moment they came back.

    Narrowed in SQL to accounts that carry an expiry at all, then compared
    in Python: binding a datetime into the comparison has to be aware or
    naive, and which one matches depends on the database — the wrong choice
    matches nothing at all, which is the worst way for a sweep to fail.
    """
    holders = (
        db.query(User)
        .filter(and_(User.credits_expire_at.isnot(None), User.ai_credits > 0))
        .all()
    )
    zeroed = 0
    for user in holders:
        if not is_expired(user):
            continue
        db.add(
            CreditLedgerEntry(
                user_id=user.id, action=EXPIRY_ACTION, amount=-user.ai_credits, balance_after=0
            )
        )
        user.ai_credits = 0
        user.credits_expire_at = None
        zeroed += 1
    if zeroed:
        db.commit()
        logger.info("Expired the balance of %d account(s)", zeroed)
    return zeroed
