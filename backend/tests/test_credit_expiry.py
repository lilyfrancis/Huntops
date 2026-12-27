"""Credits that stop being usable.

Credits belong to a plan period, so a balance sitting untouched for a year
is a liability carried indefinitely against money taken once. The rule is
the one this market already knows from airtime: a balance has one validity
date, and buying more extends the lot.

The dangerous part is not the arithmetic, it is the promise. The product
said "Nothing expires" in the wallet, so anything credited under that
sentence must keep working.
"""

import uuid
from datetime import timedelta

import pytest

from app.core.config import get_settings
from app.core.timeutil import as_utc, utcnow
from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import SubscriptionTier
from app.models.user import User
from app.services import billing, credits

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


# ---------- setting the date ----------

def test_a_grant_starts_the_clock(db_session, user):
    credits.adjust_credits(db_session, user, action="t", amount=50, valid_days=90)
    db_session.commit()

    assert user.credits_expire_at is not None
    assert timedelta(days=89) < (as_utc(user.credits_expire_at) - utcnow()) <= timedelta(days=90)


def test_buying_more_extends_the_whole_balance(db_session, user):
    """The airtime rule, and deliberately generous: the alternative is
    somebody watching credits they paid for disappear days after paying
    again."""
    credits.adjust_credits(db_session, user, action="t", amount=50, valid_days=10)
    db_session.commit()
    first = as_utc(user.credits_expire_at)

    credits.adjust_credits(db_session, user, action="t", amount=5, valid_days=90)
    db_session.commit()

    assert as_utc(user.credits_expire_at) > first + timedelta(days=70)


def test_a_shorter_grant_never_pulls_the_date_in(db_session, user):
    """A plan's thirty-day allowance arriving on top of a ninety-day top-up
    must not shorten the top-up."""
    credits.adjust_credits(db_session, user, action="pack", amount=100, valid_days=90)
    db_session.commit()
    far = as_utc(user.credits_expire_at)

    credits.adjust_credits(db_session, user, action="plan", amount=300, valid_days=30)
    db_session.commit()

    assert as_utc(user.credits_expire_at) == far


def test_a_grant_with_nothing_to_say_about_validity_leaves_it_alone(db_session, user):
    credits.adjust_credits(db_session, user, action="pack", amount=100, valid_days=90)
    db_session.commit()
    before = as_utc(user.credits_expire_at)

    credits.adjust_credits(db_session, user, action="refund", amount=5)
    db_session.commit()

    assert as_utc(user.credits_expire_at) == before


def test_spending_does_not_move_the_date(db_session, user):
    credits.adjust_credits(db_session, user, action="pack", amount=100, valid_days=90)
    db_session.commit()
    before = as_utc(user.credits_expire_at)

    credits.adjust_credits(db_session, user, action="unlock_job", amount=-5, valid_days=90)
    db_session.commit()

    assert as_utc(user.credits_expire_at) == before


# ---------- running out ----------

def test_a_lapsed_balance_is_zeroed(db_session, user):
    credits.adjust_credits(db_session, user, action="pack", amount=100, valid_days=90)
    user.credits_expire_at = utcnow() - timedelta(minutes=1)
    db_session.commit()

    assert credits.expire_if_due(db_session, user) == 100
    assert user.ai_credits == 0
    assert user.credits_expire_at is None


def test_the_drop_is_written_to_the_ledger(db_session, user):
    """The ledger is what anyone looks at when a customer asks where their
    credits went, and "the number changed" is not an answer."""
    credits.adjust_credits(db_session, user, action="pack", amount=40, valid_days=90)
    user.credits_expire_at = utcnow() - timedelta(minutes=1)
    db_session.commit()

    credits.expire_if_due(db_session, user)

    entry = (
        db_session.query(CreditLedgerEntry)
        .filter(CreditLedgerEntry.user_id == user.id, CreditLedgerEntry.action == credits.EXPIRY_ACTION)
        .one()
    )
    assert entry.amount == -40
    assert entry.balance_after == 0


def test_a_balance_still_in_date_is_untouched(db_session, user):
    credits.adjust_credits(db_session, user, action="pack", amount=100, valid_days=90)
    db_session.commit()

    assert credits.expire_if_due(db_session, user) == 0
    assert user.ai_credits == 100


def test_credits_granted_before_expiry_existed_never_lapse(db_session, user):
    """They were told nothing expires. Taking it back retroactively is the
    version of this that gets written about."""
    credits.adjust_credits(db_session, user, action="old", amount=75)
    db_session.commit()
    assert user.credits_expire_at is None

    assert credits.is_expired(user) is False
    assert credits.expire_if_due(db_session, user) == 0
    assert user.ai_credits == 75


def test_an_exempt_account_is_never_zeroed(db_session, user):
    user.unlimited_credits = True
    user.credits_expire_at = utcnow() - timedelta(days=5)
    db_session.commit()

    assert credits.is_expired(user) is False
    assert credits.expire_if_due(db_session, user) == 0


def test_the_sweep_catches_accounts_nobody_signs_into(db_session, user):
    credits.adjust_credits(db_session, user, action="pack", amount=10, valid_days=90)
    user.credits_expire_at = utcnow() - timedelta(days=2)
    db_session.commit()

    assert credits.expire_all_due(db_session) == 1
    db_session.refresh(user)
    assert user.ai_credits == 0


def test_the_sweep_leaves_balances_in_date(db_session, user):
    credits.adjust_credits(db_session, user, action="pack", amount=10, valid_days=90)
    db_session.commit()

    assert credits.expire_all_due(db_session) == 0
    assert user.ai_credits == 10


# ---------- what each purchase actually sets ----------

def test_a_bought_pack_carries_the_configured_validity(db_session, user):
    billing.handle_charge_success(db_session, {
        "reference": "pack_1",
        "customer": {"email": user.email},
        "metadata": {"user_id": str(user.id), "credits": 100, "pack": "starter"},
    })

    gap = as_utc(user.credits_expire_at) - utcnow()
    assert timedelta(days=settings.CREDIT_VALIDITY_DAYS - 1) < gap <= timedelta(
        days=settings.CREDIT_VALIDITY_DAYS
    )


def test_a_plan_allowance_lapses_with_the_plan(db_session, user):
    """Credits are for the plan period. A pass bought today gives thirty
    days of tier and thirty days of credits, not thirty and ninety."""
    billing.handle_charge_success(db_session, {
        "reference": "pass_1",
        "customer": {"email": user.email},
        "metadata": {"user_id": str(user.id), "tier": "pro", "pass_days": 30},
    })

    assert user.subscription_tier == SubscriptionTier.pro
    drift = abs(as_utc(user.credits_expire_at) - as_utc(user.tier_expires_at))
    assert drift < timedelta(seconds=1)


def test_a_lapsed_balance_is_gone_by_the_next_request(client, db_session):
    """Expiry cannot wait for a nightly sweep: the request that notices is
    the one that has to stop honouring it."""
    from tests.conftest import auth_headers, register_user

    data = register_user(client, email="lapsed-credits@example.com")
    headers = auth_headers(data["access_token"])

    account = db_session.query(User).filter(User.email == "lapsed-credits@example.com").one()
    assert account.ai_credits > 0
    account.credits_expire_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    body = client.get("/api/auth/me", headers=headers).json()

    assert body["ai_credits"] == 0


def test_signing_up_starts_the_clock(client, db_session):
    """Otherwise the one balance most likely to sit unused is the one that
    never lapses."""
    from tests.conftest import register_user

    register_user(client, email="fresh@example.com")
    account = db_session.query(User).filter(User.email == "fresh@example.com").one()

    assert account.credits_expire_at is not None


def test_the_page_is_told_how_long_credits_last(client):
    """A term nobody meets until after they have paid is the kind that gets
    disputed. It is served with the prices, publicly."""
    body = client.get("/api/billing/credit-costs").json()

    assert body["validity_days"] == settings.CREDIT_VALIDITY_DAYS


# ---------- a bigger balance gets longer to spend it ----------

def test_a_small_grant_gets_the_short_window():
    assert credits.validity_for(100) == settings.CREDIT_VALIDITY_DAYS


def test_a_large_grant_gets_the_long_window():
    """A flat window makes the largest pack the one most likely to lapse
    part-spent, which is the opposite of what a volume discount is for: the
    1,500 pack is a hundred applications, more than three a day for a
    month."""
    assert credits.validity_for(1500) == settings.CREDIT_VALIDITY_DAYS_LARGE
    assert settings.CREDIT_VALIDITY_DAYS_LARGE > settings.CREDIT_VALIDITY_DAYS


def test_the_threshold_itself_counts_as_large():
    assert credits.validity_for(settings.LARGE_CREDIT_PACK_FROM) == settings.CREDIT_VALIDITY_DAYS_LARGE
    assert credits.validity_for(settings.LARGE_CREDIT_PACK_FROM - 1) == settings.CREDIT_VALIDITY_DAYS


def test_turning_expiry_off_turns_it_off_for_every_size(monkeypatch):
    """Zero has to mean zero, including on the branch that would otherwise
    hand out the longer window."""
    monkeypatch.setattr(settings, "CREDIT_VALIDITY_DAYS", 0)

    assert credits.validity_for(50) == 0
    assert credits.validity_for(5000) == 0


def test_a_big_pack_bought_for_real_carries_the_long_window(db_session, user):
    billing.handle_charge_success(db_session, {
        "reference": "big_1",
        "customer": {"email": user.email},
        "metadata": {"user_id": str(user.id), "credits": 1500, "pack": "bulk"},
    })

    gap = as_utc(user.credits_expire_at) - utcnow()
    assert gap > timedelta(days=settings.CREDIT_VALIDITY_DAYS + 1)


def test_each_pack_says_its_own_window(client):
    """A buyer should read the answer on the button they are about to
    press, not work it out from a rule and a threshold."""
    packs = client.get("/api/billing/credit-packs").json()

    assert packs
    for pack in packs:
        assert pack["validity_days"] == credits.validity_for(pack["credits"])
    # And the two windows are actually in use across the range on offer.
    assert len({p["validity_days"] for p in packs}) > 1
