"""Subscription billing on Paystack.

The webhook is the only thing that grants a tier. A user returning from the
payment page proves nothing — the callback URL is just a redirect they could
type themselves — so the redirect only ever shows a "we're confirming" state,
and entitlement waits for a signed server-to-server event.
"""

from datetime import datetime
import logging
import uuid

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.enums import SubscriptionTier
from app.models.credit_ledger import CreditLedgerEntry
from app.models.user import User
from app.services import paystack
from app.services import credits as credits_service
from app.services.credits import adjust_credits
from app.services import tier_passes

logger = logging.getLogger(__name__)
settings = get_settings()


class PlanNotConfiguredError(Exception):
    pass


class NoSubscriptionError(Exception):
    pass


def tier_plan_codes() -> dict[SubscriptionTier, str]:
    """Read at call time, not import time, so tests can override settings."""
    return {
        SubscriptionTier.pro: settings.PAYSTACK_PLAN_PRO,
        SubscriptionTier.elite: settings.PAYSTACK_PLAN_ELITE,
    }


def tier_credits() -> dict[SubscriptionTier, int]:
    return {
        SubscriptionTier.free: settings.FREE_TIER_CREDITS,
        SubscriptionTier.pro: settings.PRO_TIER_CREDITS,
        SubscriptionTier.elite: settings.ELITE_TIER_CREDITS,
    }


def _tier_for_plan_code(plan_code: str | None) -> SubscriptionTier | None:
    if not plan_code:
        return None
    for tier, code in tier_plan_codes().items():
        if code and code == plan_code:
            return tier
    return None


def _get_or_create_customer(db: Session, user: User) -> str:
    if user.paystack_customer_code:
        return user.paystack_customer_code

    code = paystack.create_customer(email=user.email, full_name=user.full_name)
    user.paystack_customer_code = code
    db.commit()
    return code


def create_checkout_session(db: Session, user: User, tier: SubscriptionTier) -> str:
    plan_code = tier_plan_codes().get(tier)
    if not plan_code:
        raise PlanNotConfiguredError(f"No Paystack plan configured for tier '{tier.value}'")

    # Created up front so the customer exists before the first charge, which
    # keeps the customer_code on the webhook matched to a user we already know.
    _get_or_create_customer(db, user)

    return paystack.initialize_transaction(
        email=user.email,
        plan_code=plan_code,
        callback_url=f"{settings.FRONTEND_URL}/app/profile?billing=processing",
        metadata={"user_id": str(user.id), "tier": tier.value},
    )


def create_portal_session(db: Session, user: User) -> str:
    """Paystack's hosted manage-subscription page: update card, or cancel."""
    if not user.paystack_subscription_code:
        raise NoSubscriptionError("No active subscription to manage")
    return paystack.manage_subscription_link(user.paystack_subscription_code)


def cancel_subscription(db: Session, user: User) -> None:
    if not (user.paystack_subscription_code and user.paystack_email_token):
        raise NoSubscriptionError("No active subscription to cancel")
    paystack.disable_subscription(
        subscription_code=user.paystack_subscription_code, email_token=user.paystack_email_token
    )
    # The tier is not downgraded here. Paystack keeps a cancelled subscription
    # live until the period it was paid for ends, and the subscription.disable
    # webhook fires then — downgrading now would take away time already paid for.


def _set_tier(
    db: Session,
    user: User,
    tier: SubscriptionTier,
    credit_action: str,
    purchase: credits_service.Purchase | None = None,
) -> None:
    user.subscription_tier = tier
    # A plan's allowance is for the plan's month, so it lapses with it.
    adjust_credits(
        db, user, action=credit_action, amount=tier_credits()[tier],
        valid_days=tier_passes.PASS_DAYS if tier != SubscriptionTier.free else None,
        purchase=purchase,
    )
    db.commit()


def _user_from_event(db: Session, data: dict) -> User | None:
    """Find the user an event belongs to.

    Tried in order of reliability: our own metadata (only present on events
    originating from a checkout we started), then the Paystack customer code,
    then the email. Email last because it is the one a customer can change in
    Paystack without us hearing about it.
    """
    user_id = (data.get("metadata") or {}).get("user_id")
    if user_id:
        try:
            user = db.get(User, uuid.UUID(user_id))
        except (ValueError, TypeError):
            user = None
        if user:
            return user

    customer = data.get("customer") or {}
    code = customer.get("customer_code")
    if code:
        user = db.query(User).filter(User.paystack_customer_code == code).first()
        if user:
            return user

    email = customer.get("email")
    if email:
        return db.query(User).filter(User.email == email).first()

    return None


def handle_subscription_create(db: Session, data: dict) -> None:
    """The event that grants a tier — and the only place the email token
    Paystack needs for cancellation is ever visible."""
    user = _user_from_event(db, data)
    if user is None:
        logger.warning("subscription.create for an unknown customer: %s", (data.get("customer") or {}).get("email"))
        return

    plan_code = (data.get("plan") or {}).get("plan_code")
    tier = _tier_for_plan_code(plan_code)
    if tier is None:
        logger.warning("subscription.create for unrecognised plan_code=%s — tier unchanged", plan_code)
        return

    user.paystack_subscription_code = data.get("subscription_code")
    user.paystack_email_token = data.get("email_token")
    if not user.paystack_customer_code:
        user.paystack_customer_code = (data.get("customer") or {}).get("customer_code")

    amount, currency = _money(data)
    _set_tier(
        db, user, tier, credit_action=f"paystack_subscription:{tier.value}",
        purchase=credits_service.Purchase(
            item=f"{tier.value}_subscription", amount=amount, currency=currency
        ),
    )


def handle_charge_success(db: Session, data: dict) -> None:
    """A successful renewal charge: top the credits back up for the period.

    The first charge of a new subscription arrives here too, alongside
    subscription.create. Granting twice for one payment would be a real bug, so
    this only refills a user already on the plan the charge is for — the
    initial grant belongs to subscription.create, which is the event that knows
    the subscription code and email token.
    """
    user = _user_from_event(db, data)
    if user is None:
        return

    plan = data.get("plan")
    # A one-off charge (no plan) is not a renewal. It is either a credit
    # top-up or thirty days of a plan, and the metadata we sent at checkout
    # says which — a pass carries a tier, a top-up carries a credit count.
    if not isinstance(plan, dict):
        if not _grant_tier_pass(db, user, data):
            _grant_credit_pack(db, user, data)
        return

    tier = _tier_for_plan_code(plan.get("plan_code"))
    if tier is None or user.subscription_tier != tier:
        return

    amount, currency = _money(data)
    _set_tier(
        db, user, tier, credit_action=f"paystack_renewal:{tier.value}",
        purchase=credits_service.Purchase(
            item=f"{tier.value}_renewal", amount=amount, currency=currency
        ),
    )


class PassNotAvailableError(Exception):
    pass


def tier_prices() -> dict[SubscriptionTier, float]:
    return {
        SubscriptionTier.pro: settings.PRO_PRICE,
        SubscriptionTier.elite: settings.ELITE_PRICE,
    }


def buy_tier_pass(db: Session, user: User, tier: SubscriptionTier) -> str:
    """Checkout URL for thirty days of a plan, charged once.

    One-off rather than a subscription so that the payment methods an
    account can actually take — bank transfer, USSD — are available. See
    tier_passes for why that matters.

    Like a credit pack, the price and the length ride in the metadata rather
    than being looked up again at webhook time: somebody gets the deal they
    were shown, not whatever the config says by the time they finish paying.
    """
    price = tier_prices().get(tier)
    if price is None:
        raise PassNotAvailableError(f"There is no pass for the {tier.value} tier")

    return paystack.initialize_charge(
        email=user.email,
        amount=price,
        callback_url=f"{settings.FRONTEND_URL}/app/profile?pass=processing",
        metadata={
            "user_id": str(user.id),
            "tier": tier.value,
            "pass_days": tier_passes.PASS_DAYS,
        },
    )


def _money(data: dict) -> tuple[int | None, str | None]:
    """The amount actually charged, as Paystack reported it.

    Taken from the charge rather than from settings, because settings are
    today's prices and this is a record of a past sale. Minor units, kept as
    the integer the processor sent.
    """
    try:
        amount = int(data.get("amount"))
    except (TypeError, ValueError):
        amount = None
    currency = str(data.get("currency") or "").strip().upper() or None
    return amount, currency


def already_granted(db: Session, reference: str) -> bool:
    """Whether this payment has been credited, under any of the ways we grant.

    The ledger action carries the transaction reference, so it is already an
    immutable record of every grant and the natural place to ask. One
    definition because the question is asked in four places now — the two
    grant paths, the claim on return from checkout, and the sweep for
    payments the webhook never brought — and four spellings of "has this
    been paid out?" is how one of them ends up paying twice.
    """
    reference = (reference or "").strip()
    if not reference:
        return False
    return (
        db.query(CreditLedgerEntry.id)
        .filter(
            CreditLedgerEntry.action.in_(
                (f"paystack_credits:{reference}", f"paystack_pass:{reference}")
            )
        )
        .first()
        is not None
    )


def _grant_tier_pass(db: Session, user: User, data: dict) -> bool:
    """Apply a paid pass. Returns whether this charge was one.

    False means "not a pass, try the other handler" — it does not mean the
    grant failed. A charge that is a pass but cannot be granted returns True
    regardless, so that a malformed one is never silently retried as a
    credit top-up and paid out twice in a different currency of value.
    """
    metadata = data.get("metadata") or {}
    if not isinstance(metadata, dict):
        return False

    raw = str(metadata.get("tier") or "").strip()
    if not raw:
        return False
    try:
        tier = SubscriptionTier(raw)
    except ValueError:
        logger.error("Charge for user=%s named an unknown tier %r; not granting", user.id, raw)
        return True
    if tier == SubscriptionTier.free:
        logger.error("Charge for user=%s was for the free tier; not granting", user.id)
        return True

    reference = str(data.get("reference") or "").strip()
    if not reference:
        logger.error("Pass charge for user=%s had no reference; not granting", user.id)
        return True

    # The replay check lives in grant_pass, which both this and an admin
    # rescue go through — one place, so a hand-granted pass and a retried
    # webhook cannot both pay out.

    try:
        days = int(metadata.get("pass_days") or tier_passes.PASS_DAYS)
    except (TypeError, ValueError):
        days = tier_passes.PASS_DAYS

    amount, currency = _money(data)
    grant_pass(db, user, tier, days=days, reference=reference, amount=amount, currency=currency)
    return True


def grant_pass(
    db: Session,
    user: User,
    tier: SubscriptionTier,
    *,
    days: int,
    reference: str,
    amount: int | None = None,
    currency: str | None = None,
) -> datetime | None:
    """Give someone the pass they paid for.

    Shared by the webhook and by an admin putting right a payment that never
    landed, so a rescued sale is indistinguishable from one that worked:
    same tier, same expiry, same credits with the same validity, same ledger
    row with the money on it.

    Keyed on the Paystack reference, which is what makes a manual rescue
    safe. Paystack keeps retrying a webhook it never got a 200 for, so one
    granted by hand and then delivered an hour later must not pay out twice
    — and it cannot, because the second one finds this row and stops.
    """
    days = max(1, min(int(days), 366))
    action = f"paystack_pass:{reference}"
    if already_granted(db, reference):
        logger.info("Pass %s already granted to user=%s; ignoring replay", reference, user.id)
        return user.tier_expires_at

    until = tier_passes.extend(user, tier, days=days)
    adjust_credits(
        db, user, action=action, amount=tier_credits()[tier], valid_days=days,
        purchase=credits_service.Purchase(
            item=f"{tier.value}_pass", amount=amount, currency=currency
        ),
    )
    db.commit()
    logger.info("Granted %s pass to user=%s until %s (%s)", tier.value, user.id, until, reference)
    return until


class PackNotFoundError(Exception):
    pass


def buy_credits(db: Session, user: User, pack_code: str) -> str:
    """Checkout URL for a credit top-up.

    The credit count rides in the metadata rather than being looked up from
    the pack code at webhook time: if the packs are repriced or renamed
    between someone opening checkout and paying, they get what they were
    shown, not what the config now says.
    """
    pack = next((p for p in settings.credit_packs if p["code"] == pack_code), None)
    if pack is None:
        raise PackNotFoundError(f"No credit pack called '{pack_code}'")

    return paystack.initialize_charge(
        email=user.email,
        amount=pack["price"],
        callback_url=f"{settings.FRONTEND_URL}/app/profile?credits=processing",
        metadata={"user_id": str(user.id), "credits": pack["credits"], "pack": pack["code"]},
    )


def _grant_credit_pack(db: Session, user: User, data: dict) -> None:
    """Credit a top-up, once.

    Paystack retries a webhook it did not get a 200 for, and can deliver the
    same event twice on its own. Granting twice for one payment is real
    money given away, so the transaction reference is written into the
    ledger action and checked before anything is added — the ledger is
    already an immutable record of every grant, so it is the natural place
    for this rather than a second table that could disagree with it.
    """
    metadata = data.get("metadata") or {}
    if not isinstance(metadata, dict):
        return

    try:
        credits = int(metadata.get("credits") or 0)
    except (TypeError, ValueError):
        return
    if credits <= 0:
        return

    reference = str(data.get("reference") or "").strip()
    if not reference:
        # Without a reference there is no way to tell a retry from a second
        # purchase, and guessing wrong in either direction is worse than
        # asking a human to look.
        logger.error("Credit pack charge for user=%s had no reference; not granting", user.id)
        return

    action = f"paystack_credits:{reference}"
    if already_granted(db, reference):
        logger.info("Credit pack %s already granted to user=%s; ignoring replay", reference, user.id)
        return

    # The pack's code rides in the payment metadata and was being thrown
    # away, so a sale could be counted but never named. Falling back to the
    # credit count keeps a purchase attributable when an older checkout,
    # opened before this, pays in.
    pack_code = str(metadata.get("pack") or "").strip()[:40] or f"{credits}_credits"
    amount, currency = _money(data)
    adjust_credits(
        db, user, action=action, amount=credits, valid_days=credits_service.validity_for(credits),
        purchase=credits_service.Purchase(
            item=f"pack:{pack_code}", amount=amount, currency=currency
        ),
    )
    db.commit()
    logger.info("Granted %d credits to user=%s for %s", credits, user.id, reference)


def handle_subscription_disable(db: Session, data: dict) -> None:
    user = _user_from_event(db, data)
    if user is None:
        return

    # Guard against a stale event for a subscription the user has already
    # replaced with a new one — downgrading then would cancel a live upgrade.
    code = data.get("subscription_code")
    if code and user.paystack_subscription_code and code != user.paystack_subscription_code:
        logger.info("Ignoring subscription.disable for superseded subscription %s", code)
        return

    user.paystack_subscription_code = None
    user.paystack_email_token = None
    _set_tier(db, user, SubscriptionTier.free, credit_action="paystack_cancelled")


def handle_invoice_payment_failed(db: Session, data: dict) -> None:
    """Logged, not acted on. Paystack retries a failed renewal for days before
    giving up and disabling the subscription, and that disable event is what
    should downgrade — cutting access on the first failed retry would punish
    someone whose card simply needed a second attempt."""
    user = _user_from_event(db, data)
    if user:
        logger.warning("Paystack renewal failed for user=%s — awaiting retries", user.id)


_HANDLERS = {
    "subscription.create": handle_subscription_create,
    "charge.success": handle_charge_success,
    "subscription.disable": handle_subscription_disable,
    "subscription.not_renew": handle_invoice_payment_failed,
    "invoice.payment_failed": handle_invoice_payment_failed,
}


def process_webhook_event(db: Session, event: dict) -> None:
    handler = _HANDLERS.get(event.get("event", ""))
    if handler:
        handler(db, event.get("data") or {})
    else:
        logger.info("Unhandled Paystack event: %s", event.get("event"))


class NotPaid(Exception):
    """Paystack says this reference was not a completed payment."""


def claim_payment(db: Session, user: User, reference: str) -> dict:
    """Ask Paystack what happened to a payment, and grant it if it was paid.

    The webhook is how this is meant to work, and it is a single point of
    failure outside our control: a webhook URL left pointing at an old
    domain is delivered to whatever answers there, which returns 200, so
    Paystack records it as successful and never retries. That has now taken
    real money from two people on this account without the server ever
    hearing about it.

    So the buyer coming back from checkout also claims their own payment.
    Paystack's own transaction record is the authority — not the browser,
    which is why the reference is verified against their API rather than
    believed. Idempotent through exactly the same ledger check the webhook
    uses, so a payment claimed here and then delivered by webhook an hour
    later is granted once.
    """
    reference = (reference or "").strip()
    if not reference:
        raise NotPaid("No payment reference.")

    # verify_transaction returns the transaction itself: _request already
    # unwraps Paystack's "data" envelope and raises on a failed call. Looking
    # for "data" inside it found nothing, so every claim silently failed.
    data = paystack.verify_transaction(reference)
    if (data.get("status") or "").lower() != "success":
        raise NotPaid("Paystack has not recorded this payment as successful.")

    # Whose payment it is, from Paystack's record rather than the request:
    # otherwise anybody with a reference could claim somebody else's.
    paid_by = ((data.get("customer") or {}).get("email") or "").strip().lower()
    metadata = data.get("metadata") or {}
    claimed_user_id = str(metadata.get("user_id") or "") if isinstance(metadata, dict) else ""
    if paid_by and paid_by != (user.email or "").lower() and claimed_user_id != str(user.id):
        logger.warning(
            "User %s tried to claim payment %s belonging to %s", user.id, reference, paid_by
        )
        raise NotPaid("That payment belongs to another account.")

    before = user.ai_credits
    process_webhook_event(db, {"event": "charge.success", "data": data})
    db.refresh(user)
    return {
        "granted": user.ai_credits - before,
        "credits": user.ai_credits,
        "tier": user.subscription_tier.value,
    }
