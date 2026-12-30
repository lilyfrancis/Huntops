import hashlib
import hmac
import json
import logging

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.limiter import limiter
from app.core.security import get_current_user
from app.db.base import get_db
from app.models.user import User
from app.models.webhook_receipt import WebhookReceipt
from app.models.enums import SubscriptionTier
from app.schemas.billing import (
    BillingPortalOut,
    CheckoutSessionOut,
    CheckoutSessionRequest,
    CreditCostsOut,
    CreditPackOut,
    CreditPackRequest,
    PlanOut,
    SubscriptionStatusOut,
)
from app.services import billing as billing_service
from app.services import credits as credits_service
from app.services import tier_passes
from app.services.paystack import PaystackError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/billing", tags=["billing"])
settings = get_settings()


@router.post("/checkout-session", response_model=CheckoutSessionOut)
def create_checkout_session(
    payload: CheckoutSessionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CheckoutSessionOut:
    try:
        # One entry point for "buy this tier", so the UI does not have to
        # know which of the two we can currently take money through — and
        # switching back to subscriptions is a setting, not a deploy.
        if settings.BILLING_SELL_PASSES:
            url = billing_service.buy_tier_pass(db, current_user, payload.tier)
        else:
            url = billing_service.create_checkout_session(db, current_user, payload.tier)
    except (billing_service.PlanNotConfiguredError, billing_service.PassNotAvailableError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except PaystackError as e:
        logger.error("Paystack checkout failed for user=%s: %s", current_user.id, e)
        raise HTTPException(status_code=502, detail="Payment provider is unavailable — please try again shortly")
    return CheckoutSessionOut(checkout_url=url)


@router.get("/plans", response_model=list[PlanOut])
def public_plans() -> list[PlanOut]:
    """The pricing table, unauthenticated.

    Exists because the landing page had its own hardcoded copy and the two
    drifted: it advertised $29/$79 while the app charged $24/$89. A visitor
    read one number and was billed another, which reads as a bait and switch
    rather than the oversight it was. One source, no second copy to drift.
    """
    return _plans()


def _plans() -> list[PlanOut]:
    plan_codes = billing_service.tier_plan_codes()
    prices = {
        SubscriptionTier.free: 0.0,
        SubscriptionTier.pro: settings.PRO_PRICE,
        SubscriptionTier.elite: settings.ELITE_PRICE,
    }
    credits = {
        SubscriptionTier.free: settings.FREE_TIER_CREDITS,
        SubscriptionTier.pro: settings.PRO_TIER_CREDITS,
        SubscriptionTier.elite: settings.ELITE_TIER_CREDITS,
    }
    return [
        PlanOut(
            tier=tier,
            price=price,
            currency=settings.BILLING_CURRENCY,
            credits=credits[tier],
            renews=not settings.BILLING_SELL_PASSES,
            pass_days=tier_passes.PASS_DAYS,
            # A tier with no plan code cannot be bought, so the UI must not
            # offer a button that would only ever return a 400. Free needs
            # no code — signing up is how you get it. A pass is a one-off
            # charge and needs no plan on Paystack at all, so when passes
            # are what we sell, a price is the only requirement.
            available=(
                tier is SubscriptionTier.free
                or (settings.BILLING_SELL_PASSES and price > 0)
                or bool(plan_codes.get(tier))
            ),
        )
        for tier, price in prices.items()
    ]


@router.get("/credit-costs", response_model=CreditCostsOut)
def credit_costs() -> CreditCostsOut:
    """The price in credits of each action, unauthenticated.

    Public because deciding on a plan means knowing what its credits cover,
    and that is a question asked before signing up.
    """
    return CreditCostsOut(
        unlock=settings.UNLOCK_CREDIT_COST,
        tailor=settings.TAILOR_CREDIT_COST,
        concierge=settings.CONCIERGE_CREDIT_COST,
        validity_days=settings.CREDIT_VALIDITY_DAYS,
        validity_days_large=settings.CREDIT_VALIDITY_DAYS_LARGE,
    )


@router.get("/status", response_model=SubscriptionStatusOut)
def subscription_status(current_user: User = Depends(get_current_user)) -> SubscriptionStatusOut:
    return SubscriptionStatusOut(
        tier=current_user.subscription_tier,
        has_subscription=bool(current_user.paystack_subscription_code),
        # Normalised rather than served as stored: a timestamp that reaches
        # a browser without an offset is read as local time, which on the
        # last day of a pass is the difference between it looking live and
        # looking finished.
        tier_expires_at=(
            tier_passes.as_utc(current_user.tier_expires_at)
            if current_user.tier_expires_at
            else None
        ),
        currency=settings.BILLING_CURRENCY,
        # What this user could move to, which is not the same list as the
        # public pricing table: Free is a row on that table and never an
        # upgrade, so offering it here would be a button that does nothing.
        plans=[p for p in _plans() if p.tier is not SubscriptionTier.free],
    )



@router.get("/portal", response_model=BillingPortalOut)
def billing_portal(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BillingPortalOut:
    try:
        url = billing_service.create_portal_session(db, current_user)
    except billing_service.NoSubscriptionError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PaystackError as e:
        logger.error("Paystack manage link failed for user=%s: %s", current_user.id, e)
        raise HTTPException(status_code=502, detail="Payment provider is unavailable — please try again shortly")
    return BillingPortalOut(portal_url=url)


@router.post("/cancel", status_code=204)
def cancel_subscription(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    try:
        billing_service.cancel_subscription(db, current_user)
    except billing_service.NoSubscriptionError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PaystackError as e:
        logger.error("Paystack cancel failed for user=%s: %s", current_user.id, e)
        raise HTTPException(status_code=502, detail="Payment provider is unavailable — please try again shortly")


class ClaimIn(BaseModel):
    reference: str = Field(min_length=3, max_length=120)


@router.post("/claim")
@limiter.limit("20/hour")
def claim_payment(
    request: Request,
    payload: ClaimIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Grant a payment the buyer has come back from, without waiting.

    Paystack's own record is the authority, so this asks them rather than
    believing the browser. Idempotent with the webhook: both go through the
    same ledger check, so a payment claimed here and delivered an hour
    later is granted once.
    """
    try:
        return billing_service.claim_payment(db, current_user, payload.reference)
    except billing_service.NotPaid as e:
        raise HTTPException(status_code=402, detail=str(e))
    except PaystackError as e:
        logger.error("Could not verify %s: %s", payload.reference, e)
        raise HTTPException(
            status_code=502,
            detail="We could not reach the payment provider. Your payment is safe — try again shortly.",
        )


@router.post("/webhook", status_code=200)
async def paystack_webhook(request: Request, db: Session = Depends(get_db)) -> dict:
    """The only thing that can change a user's tier.

    Paystack signs the raw body with HMAC-SHA512 using the *secret key* — the
    same key used to call the API, not a separate webhook secret. Verification
    must run against the exact bytes received: re-serializing the parsed JSON
    would reorder keys and change the digest.
    """
    raw = await request.body()
    signature = request.headers.get("x-paystack-signature", "")

    # Recorded first, so a delivery that is rejected or ignored still leaves
    # a trace. "Did Paystack ever call us?" has twice been unanswerable
    # while somebody's money was missing, because a parked domain returns
    # 200 and Paystack never retries — which from here looks exactly like a
    # webhook that was never sent.
    receipt = WebhookReceipt(event="unparseable")
    try:
        peek = json.loads(raw)
        receipt.event = str(peek.get("event") or "unknown")[:60]
        reference = ((peek.get("data") or {}) if isinstance(peek, dict) else {}).get("reference")
        receipt.reference = str(reference)[:120] if reference else None
    except Exception:
        pass
    db.add(receipt)
    db.commit()

    if not settings.PAYSTACK_SECRET_KEY:
        # Without the key nothing can be verified, so nothing may be trusted.
        # Refusing loudly beats silently granting tiers to anyone who can POST.
        logger.error("Paystack webhook received but PAYSTACK_SECRET_KEY is unset — rejecting")
        raise HTTPException(status_code=503, detail="Billing is not configured")

    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw, hashlib.sha512).hexdigest()
    # compare_digest, not ==: a short-circuiting comparison leaks how much of a
    # forged signature was correct, one byte at a time.
    if not hmac.compare_digest(expected, signature):
        receipt.note = "signature did not match — wrong secret key, or not from Paystack"
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid webhook signature")

    receipt.signature_ok = True
    db.commit()

    try:
        event = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Malformed webhook payload")

    # Whether the event changed anything, and why not when it did not. An
    # event we do not handle is normal; an event we handle that granted
    # nothing is the shape of a bug worth finding.
    try:
        billing_service.process_webhook_event(db, event)
    except Exception:
        receipt.note = "handler raised — see the logs for this reference"
        db.commit()
        raise
    receipt.handled = True
    db.commit()
    return {"received": True}


@router.get("/credit-packs", response_model=list[CreditPackOut])
def list_credit_packs() -> list[CreditPackOut]:
    """Public, like /plans: the price of more credits is part of deciding
    whether to subscribe, so it cannot sit behind a login."""
    return [
        CreditPackOut(
            **pack,
            currency=settings.BILLING_CURRENCY,
            validity_days=credits_service.validity_for(pack["credits"]),
        )
        for pack in settings.credit_packs
    ]


@router.post("/buy-credits", response_model=CheckoutSessionOut)
@limiter.limit("20/hour")
def buy_credits(
    request: Request,
    payload: CreditPackRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CheckoutSessionOut:
    try:
        url = billing_service.buy_credits(db, current_user, payload.pack)
    except billing_service.PackNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PaystackError as e:
        logger.error("Credit pack checkout failed for user=%s: %s", current_user.id, e)
        raise HTTPException(status_code=502, detail="Payment provider is unavailable — please try again shortly")
    return CheckoutSessionOut(checkout_url=url)
