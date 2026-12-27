"""Plans sold thirty days at a time, instead of as subscriptions.

A Paystack subscription needs an authorisation that can be charged again
next month. Only two things can be: a card, and a direct-debit mandate. On
an account where card is not live for processing, the mandate is all that is
left, and it asks the customer for a bank login and a BVN before they have
bought anything — which they do not do.

A one-off charge has no such requirement, so it takes a bank transfer or a
USSD push, both of which work. Selling a plan as a one-off pass therefore
works today on an account that cannot take a subscription at all. What it
gives up is renewing by itself: a pass runs out and is bought again.

This module is deliberately small and free of the billing service's
dependencies, because expiry has to be checked from both the request path
and the scheduler, and neither should have to import a Paystack client to
find out whether somebody's month is up.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.models.enums import SubscriptionTier
from app.models.user import User

logger = logging.getLogger(__name__)

#: How long one pass lasts. Thirty days rather than a calendar month so that
#: what somebody buys is the same length whenever they buy it.
PASS_DAYS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    """Read a stored timestamp as UTC whether or not it kept its offset.

    Public because anyone comparing or serialising tier_expires_at needs it
    for the same reason this module does.

    DateTime(timezone=True) keeps the offset on Postgres and silently drops
    it on SQLite, so the same comparison works on one backend and raises
    "can't compare offset-naive and offset-aware datetimes" under test — or
    the other way round, on any deployment that is not Postgres. Everything
    written here is UTC, so reattaching it is a restatement of fact rather
    than a guess.
    """
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def is_expired(user: User, *, now: datetime | None = None) -> bool:
    """Whether this account's pass has run out.

    A null expiry is not an expired pass — it is an account whose tier does
    not lapse on its own: every free account, and any real subscription,
    which ends when Paystack says so and not before.
    """
    if user.tier_expires_at is None:
        return False
    if user.subscription_tier == SubscriptionTier.free:
        return False
    return as_utc(user.tier_expires_at) <= (now or _now())


def expire_if_due(db: Session, user: User) -> bool:
    """Drop a lapsed pass back to free. Returns whether anything changed.

    Credits are deliberately left alone. The product tells people that
    credits do not expire, and taking back what they already paid for
    because a month ended would make that a lie. Nor are free credits
    granted here: a monthly top-up for letting a pass lapse would be a
    standing invitation never to renew.
    """
    if not is_expired(user, now=_now()):
        return False

    was = user.subscription_tier
    user.subscription_tier = SubscriptionTier.free
    user.tier_expires_at = None
    db.commit()
    logger.info("Pass expired for user=%s (was %s)", user.id, was.value)
    return True


def expire_all_due(db: Session) -> int:
    """Sweep every lapsed pass. Returns how many were dropped.

    The request path expires a pass the moment its owner is seen, which
    covers anyone still using the product. This exists for everyone else:
    an account nobody signs into would otherwise keep its tier indefinitely
    and go on receiving a paid digest and paid autopilot runs for free.
    """
    # Narrowed in SQL to accounts that hold a pass at all, then compared in
    # Python. Binding a datetime into the comparison would have to be either
    # aware or naive, and which one matches depends on the database — the
    # wrong choice silently matches nothing, which is the worst way for an
    # expiry sweep to fail. The rows that reach Python are the paying
    # accounts, so there are few of them by definition.
    holders = (
        db.query(User)
        .filter(
            and_(
                User.tier_expires_at.isnot(None),
                User.subscription_tier != SubscriptionTier.free,
            )
        )
        .all()
    )
    now = _now()
    due = [u for u in holders if as_utc(u.tier_expires_at) <= now]
    for user in due:
        user.subscription_tier = SubscriptionTier.free
        user.tier_expires_at = None
    if due:
        db.commit()
        logger.info("Expired %d lapsed pass(es)", len(due))
    return len(due)


def extend(user: User, tier: SubscriptionTier, *, days: int = PASS_DAYS) -> datetime:
    """Work out the new expiry for a pass just paid for, and apply it.

    Buying more of the tier already held adds to what is left, so renewing
    early costs nobody the days they have already paid for. Buying a
    *different* tier starts afresh from now, because the two cannot both be
    in force and queueing one behind the other would leave somebody who paid
    for Elite today still on Pro tomorrow with no way to tell why.
    """
    now = _now()
    current = as_utc(user.tier_expires_at) if user.tier_expires_at else None
    running = current if current and current > now else None
    base = running if (running and user.subscription_tier == tier) else now

    user.subscription_tier = tier
    user.tier_expires_at = base + timedelta(days=days)
    return user.tier_expires_at
