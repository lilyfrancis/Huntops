from datetime import datetime
from pydantic import BaseModel

from app.models.enums import SubscriptionTier


class CheckoutSessionRequest(BaseModel):
    tier: SubscriptionTier


class CheckoutSessionOut(BaseModel):
    checkout_url: str


class BillingPortalOut(BaseModel):
    portal_url: str


class PlanOut(BaseModel):
    tier: SubscriptionTier
    price: float
    currency: str
    available: bool
    # Sent for the same reason the price is: the landing page had its own
    # copy of these and they went stale the moment the plans were resized.
    credits: int
    # Whether buying this grants a fixed stretch of days that then runs out,
    # rather than a subscription that renews. The page has to say which:
    # "a month" beside something that will not renew is a promise broken
    # thirty days later, by which time nobody remembers what they were told.
    renews: bool
    pass_days: int


class SubscriptionStatusOut(BaseModel):
    tier: SubscriptionTier
    # False for a free user, and also for a paid one whose subscription was
    # cancelled but whose paid period hasn't run out yet — in that state there
    # is nothing left to manage, so the UI must not offer to manage it.
    has_subscription: bool
    # When a one-off pass runs out. Null on a free account and on a real
    # subscription, neither of which ends on a date known in advance.
    tier_expires_at: datetime | None = None
    currency: str
    # Served rather than hardcoded in the UI: the real price lives on the
    # Paystack plan, and a figure duplicated in the React tree is a figure
    # that will eventually disagree with what the card is actually charged.
    plans: list[PlanOut]


class CreditCostsOut(BaseModel):
    """What one of each chargeable action costs.

    Served for the same reason the prices are. The pricing page shows what a
    month of credits buys, and that arithmetic has to use the numbers the
    charging code actually uses — a second copy in the UI would quietly start
    promising a count the product does not honour.
    """

    unlock: int
    tailor: int
    concierge: int
    # How long a credit stays usable. Served with the prices because the two
    # are one fact: what an action costs and how long you have to spend it
    # are both terms of the same purchase, and a page that can render one
    # without the other will.
    validity_days: int
    # The longer window, for the larger packs. Both are served because the
    # pricing table has to state the rule without having the pack list in
    # front of it.
    validity_days_large: int


class CreditPackOut(BaseModel):
    code: str
    credits: int
    # This pack's own window, rather than the rule and a threshold for the
    # page to apply itself. A buyer should read the answer on the button
    # they are about to press, not work it out.
    validity_days: int
    price: float
    currency: str


class CreditPackRequest(BaseModel):
    pack: str
