"""Plans sold thirty days at a time.

A Paystack subscription needs a card or a direct-debit mandate. On an
account whose card channel is not live, the mandate is all that is left and
it asks a first-time customer for a bank login and a BVN. A one-off charge
has no such requirement and takes a bank transfer or USSD, so a plan can be
sold as a pass where a subscription cannot be sold at all.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import get_settings
from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import SubscriptionTier
from app.models.user import User
from app.services import billing, tier_passes

settings = get_settings()


@pytest.fixture
def user(db_session):
    account = User(
        email=f"{uuid.uuid4()}@example.com",
        password_hash="x",
        full_name="Amara Obi",
        role="job_seeker",
    )
    db_session.add(account)
    db_session.commit()
    return account


def _now():
    return datetime.now(timezone.utc)


def _charge(user, *, tier="pro", reference="ref_1", days=30):
    """A charge.success webhook body for a pass, as Paystack sends it."""
    return {
        "reference": reference,
        "customer": {"email": user.email},
        "metadata": {"user_id": str(user.id), "tier": tier, "pass_days": days},
    }


# ---------- granting ----------

def test_paying_for_a_pass_grants_the_tier_and_its_credits(db_session, user):
    before = user.ai_credits

    billing.handle_charge_success(db_session, _charge(user))

    assert user.subscription_tier == SubscriptionTier.pro
    assert user.ai_credits == before + settings.PRO_TIER_CREDITS
    assert user.tier_expires_at is not None
    # Thirty days, give or take the moment the test ran.
    assert timedelta(days=29, hours=23) < (tier_passes.as_utc(user.tier_expires_at) - _now()) <= timedelta(days=30)


def test_a_replayed_webhook_does_not_grant_twice(db_session, user):
    """Paystack retries anything it did not get a 200 for, and can deliver
    the same event twice unprompted. Granting twice is real money."""
    billing.handle_charge_success(db_session, _charge(user, reference="ref_dup"))
    credits_after_first = user.ai_credits
    expiry_after_first = user.tier_expires_at

    billing.handle_charge_success(db_session, _charge(user, reference="ref_dup"))

    assert user.ai_credits == credits_after_first
    assert user.tier_expires_at == expiry_after_first


def test_renewing_early_adds_to_what_is_left(db_session, user):
    """Nobody should lose days they have already paid for by renewing
    before the old pass runs out."""
    billing.handle_charge_success(db_session, _charge(user, reference="r1"))
    first = tier_passes.as_utc(user.tier_expires_at)

    billing.handle_charge_success(db_session, _charge(user, reference="r2"))

    assert (tier_passes.as_utc(user.tier_expires_at) - first) > timedelta(days=29)


def test_switching_tier_starts_the_new_one_from_today(db_session, user):
    """Pro and Elite cannot both be in force, and queueing one behind the
    other would leave somebody who paid for Elite today still on Pro
    tomorrow with no way to tell why."""
    billing.handle_charge_success(db_session, _charge(user, tier="pro", reference="r1"))

    billing.handle_charge_success(db_session, _charge(user, tier="elite", reference="r2"))

    assert user.subscription_tier == SubscriptionTier.elite
    assert (tier_passes.as_utc(user.tier_expires_at) - _now()) <= timedelta(days=30)


def test_a_credit_top_up_is_still_a_credit_top_up(db_session, user):
    """Passes and packs arrive through the same event with different
    metadata. A pack must not be mistaken for a pass."""
    before = user.ai_credits

    billing.handle_charge_success(db_session, {
        "reference": "pack_1",
        "customer": {"email": user.email},
        "metadata": {"user_id": str(user.id), "credits": 100, "pack": "starter"},
    })

    assert user.ai_credits == before + 100
    assert user.subscription_tier == SubscriptionTier.free
    assert user.tier_expires_at is None


def test_a_charge_naming_an_unknown_tier_grants_nothing(db_session, user):
    """And is not retried as a top-up, which would pay out in a different
    currency of value for a payment nobody can account for."""
    before = user.ai_credits

    billing.handle_charge_success(db_session, {
        "reference": "r1",
        "customer": {"email": user.email},
        "metadata": {"user_id": str(user.id), "tier": "platinum", "credits": 500},
    })

    assert user.ai_credits == before
    assert user.subscription_tier == SubscriptionTier.free


def test_a_pass_charge_without_a_reference_grants_nothing(db_session, user):
    """Without one there is no way to tell a retry from a second purchase,
    and guessing wrong in either direction is worse than asking a human."""
    before = user.ai_credits

    billing.handle_charge_success(db_session, {
        "customer": {"email": user.email},
        "metadata": {"user_id": str(user.id), "tier": "pro"},
    })

    assert user.ai_credits == before
    assert user.subscription_tier == SubscriptionTier.free


def test_an_absurd_length_is_clamped(db_session, user):
    """The length rides in metadata so somebody gets what they were shown.
    That is also a number worth bounding before it reaches the database."""
    billing.handle_charge_success(db_session, _charge(user, days=99999))

    assert (tier_passes.as_utc(user.tier_expires_at) - _now()) <= timedelta(days=366)


# ---------- running out ----------

def test_a_lapsed_pass_drops_back_to_free(db_session, user):
    user.subscription_tier = SubscriptionTier.pro
    user.tier_expires_at = _now() - timedelta(minutes=1)
    db_session.commit()

    assert tier_passes.expire_if_due(db_session, user) is True
    assert user.subscription_tier == SubscriptionTier.free
    assert user.tier_expires_at is None


def test_a_pass_still_running_is_left_alone(db_session, user):
    user.subscription_tier = SubscriptionTier.pro
    user.tier_expires_at = _now() + timedelta(days=1)
    db_session.commit()

    assert tier_passes.expire_if_due(db_session, user) is False
    assert user.subscription_tier == SubscriptionTier.pro


def test_expiring_does_not_take_back_credits(db_session, user):
    """The product tells people credits do not expire. Clawing back what
    they already paid for because a month ended would make that a lie."""
    billing.handle_charge_success(db_session, _charge(user))
    credits = user.ai_credits
    user.tier_expires_at = _now() - timedelta(minutes=1)
    db_session.commit()

    tier_passes.expire_if_due(db_session, user)

    assert user.ai_credits == credits


def test_expiring_does_not_hand_out_free_credits(db_session, user):
    """A monthly top-up for letting a pass lapse would be a standing
    invitation never to renew."""
    billing.handle_charge_success(db_session, _charge(user))
    credits = user.ai_credits
    user.tier_expires_at = _now() - timedelta(minutes=1)
    db_session.commit()

    tier_passes.expire_if_due(db_session, user)

    granted_after = (
        db_session.query(CreditLedgerEntry)
        .filter(CreditLedgerEntry.user_id == user.id, CreditLedgerEntry.amount > 0)
        .count()
    )
    assert user.ai_credits == credits
    # Nothing was granted by the expiry itself.
    assert granted_after >= 1


def test_a_real_subscription_never_expires_on_a_date(db_session, user):
    """A subscription ends when Paystack says so. A null expiry is not a
    lapsed pass, and must not be treated as one."""
    user.subscription_tier = SubscriptionTier.elite
    user.tier_expires_at = None
    db_session.commit()

    assert tier_passes.is_expired(user) is False
    assert tier_passes.expire_if_due(db_session, user) is False
    assert user.subscription_tier == SubscriptionTier.elite


def test_the_sweep_catches_accounts_nobody_signs_into(db_session, user):
    """The request path expires a pass the moment its owner is seen. This
    is for everyone else, who would otherwise keep a paid digest for good."""
    user.subscription_tier = SubscriptionTier.pro
    user.tier_expires_at = _now() - timedelta(days=3)
    db_session.commit()

    assert tier_passes.expire_all_due(db_session) == 1
    db_session.refresh(user)
    assert user.subscription_tier == SubscriptionTier.free


def test_the_sweep_leaves_live_passes_and_subscriptions(db_session, user):
    user.subscription_tier = SubscriptionTier.pro
    user.tier_expires_at = _now() + timedelta(days=5)
    db_session.commit()

    assert tier_passes.expire_all_due(db_session) == 0
    assert user.subscription_tier == SubscriptionTier.pro


# ---------- which thing gets sold ----------

def test_buying_a_tier_uses_a_one_off_charge_when_passes_are_on(db_session, user, monkeypatch):
    """The point of the whole exercise: a one-off charge can be paid by
    bank transfer or USSD, and a subscription cannot."""
    seen = {}

    def fake_charge(**kwargs):
        seen.update(kwargs)
        return "https://checkout.test/x"

    monkeypatch.setattr(billing.paystack, "initialize_charge", fake_charge)

    url = billing.buy_tier_pass(db_session, user, SubscriptionTier.pro)

    assert url == "https://checkout.test/x"
    assert seen["amount"] == settings.PRO_PRICE
    assert seen["metadata"]["tier"] == "pro"
    assert seen["metadata"]["pass_days"] == tier_passes.PASS_DAYS


def test_there_is_no_pass_for_the_free_tier(db_session, user):
    with pytest.raises(billing.PassNotAvailableError):
        billing.buy_tier_pass(db_session, user, SubscriptionTier.free)


# ---------- what the endpoint sells ----------

def _register(client, email):
    from tests.conftest import auth_headers, register_user

    return auth_headers(register_user(client, email=email)["access_token"])


def test_the_buy_button_sells_a_pass_by_default(client, monkeypatch):
    """One entry point for "buy this tier", so the page does not have to
    know which of the two we can currently take money through."""
    calls = {}
    monkeypatch.setattr(
        billing.paystack, "initialize_charge",
        lambda **kw: calls.update(kw) or "https://checkout.test/pass",
    )
    monkeypatch.setattr(
        billing.paystack, "initialize_transaction",
        lambda **kw: pytest.fail("a subscription was started while passes are on"),
    )
    monkeypatch.setattr(billing.paystack, "create_customer", lambda **kw: "CUS_x")

    headers = _register(client, "pass-buyer@example.com")
    resp = client.post("/api/billing/checkout-session", json={"tier": "pro"}, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["checkout_url"] == "https://checkout.test/pass"
    assert calls["metadata"]["tier"] == "pro"


def test_turning_passes_off_goes_back_to_subscriptions(client, monkeypatch):
    """Switching back once card payments work is a setting, not a deploy."""
    monkeypatch.setattr(settings, "BILLING_SELL_PASSES", False)
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_PRO", "PLN_pro")
    monkeypatch.setattr(billing.paystack, "create_customer", lambda **kw: "CUS_x")
    monkeypatch.setattr(
        billing.paystack, "initialize_charge",
        lambda **kw: pytest.fail("a one-off pass was sold while subscriptions are on"),
    )
    monkeypatch.setattr(
        billing.paystack, "initialize_transaction", lambda **kw: "https://checkout.test/sub"
    )

    headers = _register(client, "sub-buyer@example.com")
    resp = client.post("/api/billing/checkout-session", json={"tier": "pro"}, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["checkout_url"] == "https://checkout.test/sub"


def test_a_plan_is_buyable_without_a_paystack_plan_code_when_passes_are_on(client, monkeypatch):
    """A pass is a one-off charge and needs no plan on Paystack at all. The
    button was hidden whenever a plan code was missing, which would hide
    every plan on exactly the accounts passes exist to serve."""
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_PRO", "")
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_ELITE", "")

    headers = _register(client, "no-plan-codes@example.com")
    body = client.get("/api/billing/status", headers=headers).json()

    assert body["plans"]
    assert all(p["available"] for p in body["plans"])
    assert all(p["renews"] is False for p in body["plans"])


def test_the_page_is_told_a_pass_does_not_renew(client):
    """"a month" beside something that will not renew is a promise broken
    thirty days later, by which time nobody remembers what they were told."""
    headers = _register(client, "renews-flag@example.com")
    body = client.get("/api/billing/status", headers=headers).json()

    assert all(p["renews"] is False for p in body["plans"])
    assert all(p["pass_days"] == tier_passes.PASS_DAYS for p in body["plans"])


def test_a_lapsed_pass_is_gone_by_the_next_request(client, db_session, monkeypatch):
    """Expiry cannot wait for a nightly sweep: the request that notices is
    the one that has to stop honouring it."""
    monkeypatch.setattr(billing.paystack, "initialize_charge", lambda **kw: "https://x.test")
    headers = _register(client, "lapsing@example.com")

    account = db_session.query(User).filter(User.email == "lapsing@example.com").one()
    account.subscription_tier = SubscriptionTier.elite
    account.tier_expires_at = _now() - timedelta(seconds=1)
    db_session.commit()

    body = client.get("/api/billing/status", headers=headers).json()

    assert body["tier"] == "free"
    assert body["tier_expires_at"] is None


# ---------- coming back from Paystack ----------

def test_every_checkout_returns_with_a_marker_the_page_listens_for(db_session, user, monkeypatch):
    """The profile page shows the "payment received" notice and re-checks
    entitlement off a query marker. It listened for ?billing only, while a
    pass returned ?pass and a top-up ?credits — so the two paths that
    actually take money landed on a page that said nothing had happened,
    and never refreshed, so the Purchase pixel event had no new data to
    fire on.

    The page now accepts all three. This pins the set: a fourth marker
    added here without teaching the page about it fails rather than
    silently breaking a payment confirmation.
    """
    KNOWN = {"pass", "billing", "credits"}
    seen = []

    monkeypatch.setattr(
        billing.paystack, "initialize_charge",
        lambda **kw: seen.append(kw["callback_url"]) or "https://x.test",
    )
    monkeypatch.setattr(
        billing.paystack, "initialize_transaction",
        lambda **kw: seen.append(kw["callback_url"]) or "https://x.test",
    )
    monkeypatch.setattr(billing.paystack, "create_customer", lambda **kw: "CUS_x")
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_PRO", "PLN_pro")

    billing.buy_tier_pass(db_session, user, SubscriptionTier.pro)
    billing.create_checkout_session(db_session, user, SubscriptionTier.pro)
    billing.buy_credits(db_session, user, settings.credit_packs[0]["code"])

    assert len(seen) == 3
    for url in seen:
        query = url.split("?", 1)[1]
        key, _, value = query.partition("=")
        assert value == "processing", url
        assert key in KNOWN, f"{key} is not a marker the profile page listens for"
