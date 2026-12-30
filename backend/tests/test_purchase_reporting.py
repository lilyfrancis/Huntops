"""Who paid, for what, and how much.

The ledger counted credits and never money, and the pack's name arrived in
the payment metadata only to be discarded — so "which package did they buy"
could not be answered from our own records, only guessed by matching a
credit count against the current price list.

Guessing would have been wrong. The packs were repriced and a plan's grant
changed within a week of launch, so revenue derived from today's settings
misreports every earlier sale, in the flattering direction.
"""

import uuid
from datetime import datetime, timedelta, timezone

from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import SubscriptionTier, UserRole
from app.models.user import User
from app.services import growth
from app.services.credits import Purchase, adjust_credits
from tests.conftest import auth_headers, register_user


def _admin_headers(client, email="buyer-admin@realmail.co"):
    data = register_user(client, email=email)
    from app.db.base import SessionLocal

    session = SessionLocal()
    user = session.query(User).filter(User.email == email).one()
    user.role = UserRole.admin
    session.commit()
    session.close()
    resp = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    assert resp.status_code == 200, resp.text
    return auth_headers(resp.json()["access_token"])


def _buyer(db, email, *, tier=SubscriptionTier.free) -> User:
    user = User(
        email=email, full_name="Buyer", password_hash="x", role=UserRole.job_seeker,
        subscription_tier=tier, ai_credits=0, is_approved=True,
    )
    db.add(user)
    db.commit()
    return user


def _sale(db, user, item, minor, credits=100, currency="NGN"):
    adjust_credits(
        db, user, action=f"paystack_credits:{uuid.uuid4()}", amount=credits,
        purchase=Purchase(item=item, amount=minor, currency=currency),
    )
    db.commit()


# ---------- what the report says ----------

def test_each_package_is_reported_separately(client, db_session):
    a = _buyer(db_session, "a@realmail.co")
    b = _buyer(db_session, "b@realmail.co")
    _sale(db_session, a, "pack:starter", 800_000)
    _sale(db_session, b, "pack:starter", 800_000)
    _sale(db_session, b, "pack:bulk", 9_000_000)

    report = growth.purchase_report(db_session)
    by_item = {r["item"]: r for r in report["items"]}

    assert by_item["pack:starter"]["purchases"] == 2
    assert by_item["pack:starter"]["buyers"] == 2
    assert by_item["pack:bulk"]["purchases"] == 1
    assert by_item["pack:bulk"]["revenue"] == "NGN 90,000.00"


def test_revenue_is_what_was_charged_not_what_it_costs_today(client, db_session):
    """The whole reason the amount is stored. A sale at the old price must
    keep reporting at the old price after a repricing."""
    user = _buyer(db_session, "early@realmail.co")
    _sale(db_session, user, "pack:starter", 500_000)   # bought at NGN 5,000

    from app.core.config import get_settings

    settings = get_settings()
    settings.CREDIT_PACKS = "starter:100:8000"          # repriced since

    report = growth.purchase_report(db_session)

    assert report["items"][0]["revenue"] == "NGN 5,000.00"


def test_a_sale_we_cannot_price_is_named_rather_than_dropped(client, db_session):
    """Rows predating this have no item and no amount. A total that quietly
    omits them is worse than one that says what it cannot account for."""
    user = _buyer(db_session, "old@realmail.co")
    db_session.add(
        CreditLedgerEntry(user_id=user.id, action="paystack_credits:old-ref",
                          amount=100, balance_after=100)
    )
    db_session.commit()

    report = growth.purchase_report(db_session)

    assert report["unpriced_purchases"] == 1
    assert report["items"][-1]["item"] == "unrecorded"
    assert report["items"][-1]["revenue"] is None


def test_a_top_up_counts_as_a_sale_but_not_as_an_upgrade(client, db_session):
    """Both are money. Only one is a conversion to a plan, and the ad
    funnel's upgrade column must not count a top-up as one."""
    user = _buyer(db_session, "topup@realmail.co")
    _sale(db_session, user, "pack:taste", 200_000)

    assert growth.purchase_report(db_session)["paying_users"] == 1
    assert user.id not in growth._paid_user_ids(db_session)


# ---------- the users list ----------

def test_users_can_be_filtered_to_people_who_have_paid(client, db_session):
    headers = _admin_headers(client)
    payer = _buyer(db_session, "payer@realmail.co")
    _buyer(db_session, "freeloader@realmail.co")
    _sale(db_session, payer, "pack:starter", 800_000)

    paid = client.get("/api/admin/users?paid=true", headers=headers).json()
    unpaid = client.get("/api/admin/users?paid=false", headers=headers).json()

    assert [u["email"] for u in paid] == ["payer@realmail.co"]
    assert "freeloader@realmail.co" in [u["email"] for u in unpaid]
    assert "payer@realmail.co" not in [u["email"] for u in unpaid]


def test_a_lapsed_customer_is_still_a_customer(client, db_session):
    """Their pass ran out so their tier is free again. Filing them with
    people who never paid is how you lose a renewal."""
    headers = _admin_headers(client, "admin-lapsed@realmail.co")
    lapsed = _buyer(db_session, "lapsed@realmail.co", tier=SubscriptionTier.free)
    _sale(db_session, lapsed, "pro_pass", 750_000)

    on_free = client.get(f"/api/admin/users?plan=free", headers=headers).json()
    have_paid = client.get("/api/admin/users?paid=true", headers=headers).json()

    assert "lapsed@realmail.co" in [u["email"] for u in on_free]
    assert "lapsed@realmail.co" in [u["email"] for u in have_paid]


def test_each_row_says_what_they_bought_and_what_they_spent(client, db_session):
    headers = _admin_headers(client, "admin-rows@realmail.co")
    user = _buyer(db_session, "spender@realmail.co")
    _sale(db_session, user, "pack:bulk", 9_000_000)
    _sale(db_session, user, "pack:taste", 200_000)

    row = [
        u for u in client.get("/api/admin/users?paid=true", headers=headers).json()
        if u["email"] == "spender@realmail.co"
    ][0]

    assert row["purchases"] == 2
    assert row["spend_minor"] == 9_200_000
    assert row["spend"] == "NGN 92,000.00"


def test_the_list_can_be_filtered_by_plan(client, db_session):
    headers = _admin_headers(client, "admin-plan@realmail.co")
    _buyer(db_session, "elite@realmail.co", tier=SubscriptionTier.elite)
    _buyer(db_session, "plain@realmail.co")

    rows = client.get("/api/admin/users?plan=elite", headers=headers).json()

    assert [u["email"] for u in rows] == ["elite@realmail.co"]


def test_searching_for_a_wildcard_does_not_return_everybody(client, db_session):
    """An unescaped LIKE term turns a search box into a full table scan
    that looks like a match."""
    headers = _admin_headers(client, "admin-search@realmail.co")
    _buyer(db_session, "someone@realmail.co")

    rows = client.get("/api/admin/users?q=%25", headers=headers).json()

    assert rows == []


def test_sorting_by_spend_puts_the_biggest_first(client, db_session):
    headers = _admin_headers(client, "admin-sort@realmail.co")
    small = _buyer(db_session, "small@realmail.co")
    big = _buyer(db_session, "big@realmail.co")
    _sale(db_session, small, "pack:taste", 200_000)
    _sale(db_session, big, "pack:bulk", 9_000_000)

    rows = client.get("/api/admin/users?paid=true&sort=spend", headers=headers).json()

    assert [u["email"] for u in rows][:2] == ["big@realmail.co", "small@realmail.co"]


def test_the_report_needs_an_admin(client):
    assert client.get("/api/admin/purchases").status_code in (401, 403)


# ---------- what the webhook actually writes down ----------
#
# The reports are only as honest as the record under them, and the record is
# written exactly once: here, when Paystack says the money arrived.

import hashlib
import hmac
import json

from app.core.config import get_settings
from app.db.base import SessionLocal

_settings = get_settings()


def _signed(client, event: dict):
    raw = json.dumps(event).encode()
    signature = hmac.new(_settings.PAYSTACK_SECRET_KEY.encode(), raw, hashlib.sha512).hexdigest()
    return client.post(
        "/api/billing/webhook",
        content=raw,
        headers={"x-paystack-signature": signature, "content-type": "application/json"},
    )


def _ledger_for(user_id):
    session = SessionLocal()
    try:
        return (
            session.query(CreditLedgerEntry)
            .filter(CreditLedgerEntry.user_id == user_id,
                    CreditLedgerEntry.purchase_item.isnot(None))
            .all()
        )
    finally:
        session.close()


def test_a_top_up_records_the_pack_and_what_was_charged(client, db_session):
    """The pack's code was arriving in the metadata and being discarded, so
    a sale could be counted but never named."""
    user = _buyer(db_session, "webhook-pack@realmail.co")

    resp = _signed(client, {
        "event": "charge.success",
        "data": {
            "reference": "ref-pack-1",
            "amount": 800_000,
            "currency": "NGN",
            "metadata": {"user_id": str(user.id), "credits": 100, "pack": "starter"},
        },
    })

    assert resp.status_code == 200
    rows = _ledger_for(user.id)
    assert len(rows) == 1
    assert rows[0].purchase_item == "pack:starter"
    assert rows[0].purchase_amount == 800_000
    assert rows[0].purchase_currency == "NGN"


def test_a_pass_records_the_tier_and_what_was_charged(client, db_session):
    user = _buyer(db_session, "webhook-pass@realmail.co")

    resp = _signed(client, {
        "event": "charge.success",
        "data": {
            "reference": "ref-pass-1",
            "amount": 750_000,
            "currency": "NGN",
            "metadata": {"user_id": str(user.id), "tier": "pro", "pass_days": 30},
        },
    })

    assert resp.status_code == 200
    rows = _ledger_for(user.id)
    assert len(rows) == 1
    assert rows[0].purchase_item == "pro_pass"
    assert rows[0].purchase_amount == 750_000


def test_a_replayed_payment_is_not_counted_twice(client, db_session):
    """Paystack retries anything it did not get a 200 for. Counting a
    retry as a second sale would overstate revenue as well as give credits
    away."""
    user = _buyer(db_session, "webhook-replay@realmail.co")
    event = {
        "event": "charge.success",
        "data": {
            "reference": "ref-same",
            "amount": 800_000,
            "currency": "NGN",
            "metadata": {"user_id": str(user.id), "credits": 100, "pack": "starter"},
        },
    }

    _signed(client, event)
    _signed(client, event)

    assert len(_ledger_for(user.id)) == 1


def test_a_charge_with_no_amount_still_names_what_was_bought(client, db_session):
    """A missing amount must not lose the sale. Reported as unpriced beats
    not reported at all."""
    user = _buyer(db_session, "webhook-noamount@realmail.co")

    _signed(client, {
        "event": "charge.success",
        "data": {
            "reference": "ref-no-amount",
            "metadata": {"user_id": str(user.id), "credits": 100, "pack": "taste"},
        },
    })

    rows = _ledger_for(user.id)
    assert len(rows) == 1
    assert rows[0].purchase_item == "pack:taste"
    assert rows[0].purchase_amount is None


# ---------- narrowing to a date range ----------

def _dated_sale(db, user, item, minor, when):
    """A sale with a chosen timestamp, written straight to the ledger."""
    row = CreditLedgerEntry(
        user_id=user.id, action=f"paystack_credits:{uuid.uuid4()}", amount=100,
        balance_after=100, purchase_item=item, purchase_amount=minor,
        purchase_currency="NGN",
    )
    db.add(row)
    db.flush()
    row.created_at = when.astimezone(timezone.utc)
    db.commit()


def test_a_range_leaves_out_what_falls_before_it(client, db_session):
    user = _buyer(db_session, "ranged@realmail.co")
    now = datetime.now(timezone.utc)
    _dated_sale(db_session, user, "pack:starter", 800_000, now - timedelta(days=1))
    _dated_sale(db_session, user, "pack:bulk", 9_000_000, now - timedelta(days=40))

    recent = growth.purchase_report(db_session, days=7, now=now)
    everything = growth.purchase_report(db_session)

    assert [r["item"] for r in recent["items"]] == ["pack:starter"]
    assert {r["item"] for r in everything["items"]} == {"pack:starter", "pack:bulk"}


def test_the_total_and_the_buyer_count_follow_the_range(client, db_session):
    """A footer that totals everything under rows that show a week is a
    figure someone will read off and act on."""
    old_buyer = _buyer(db_session, "old-buyer@realmail.co")
    new_buyer = _buyer(db_session, "new-buyer@realmail.co")
    now = datetime.now(timezone.utc)
    _dated_sale(db_session, old_buyer, "pack:bulk", 9_000_000, now - timedelta(days=40))
    _dated_sale(db_session, new_buyer, "pack:taste", 200_000, now)

    report = growth.purchase_report(db_session, days=7, now=now)

    assert report["paying_users"] == 1
    assert report["totals"] == [
        {"currency": "NGN", "revenue_minor": 200_000, "revenue": "NGN 2,000.00"}
    ]


def test_a_day_runs_to_the_reporting_timezones_midnight(client, db_session):
    """The server runs an hour behind Lagos, so the two calendars disagree
    for an hour either side of midnight.

    Checked at half past midnight Lagos time with a sale from eleven the
    previous evening: that sale was yesterday in Lagos and must not be in
    "today". On UTC days it would be — the UTC day is still the 29th, and
    the sale lands inside it. So this fails if the window is ever computed
    in UTC, which a looser version of this test did not.
    """
    tz = growth.reporting_timezone()
    lagos_now = datetime(2026, 12, 30, 0, 30, tzinfo=tz)
    yesterday_evening = datetime(2026, 12, 29, 23, 0, tzinfo=tz)

    user = _buyer(db_session, "midnight@realmail.co")
    _dated_sale(db_session, user, "pack:taste", 200_000, yesterday_evening)

    today = growth.purchase_report(db_session, days=1, now=lagos_now)
    both_days = growth.purchase_report(db_session, days=2, now=lagos_now)

    assert today["items"] == []
    assert [r["item"] for r in both_days["items"]] == ["pack:taste"]
    assert today["timezone"] == str(tz)


def test_the_range_spans_the_same_days_as_the_signup_tiles(client, db_session):
    """Two halves of one page disagreeing about what a week is would be
    read as the sales being wrong."""
    now = datetime.now(timezone.utc)

    assert growth.reporting_window_start(growth.WINDOW_DAYS, now) == growth._visit_day_bounds(now)[1]
    assert growth.reporting_window_start(1, now) == growth._visit_day_bounds(now)[0]


def test_the_endpoint_takes_a_range(client, db_session):
    headers = _admin_headers(client, "admin-range@realmail.co")
    user = _buyer(db_session, "endpoint-range@realmail.co")
    _dated_sale(db_session, user, "pack:starter", 800_000, datetime.now(timezone.utc))

    scoped = client.get("/api/admin/purchases?days=7", headers=headers).json()
    everything = client.get("/api/admin/purchases", headers=headers).json()

    assert scoped["days"] == 7 and scoped["since"] is not None
    assert everything["days"] is None and everything["since"] is None
    assert len(scoped["items"]) == 1


def test_an_absurd_range_is_refused_rather_than_silently_clamped(client):
    headers = _admin_headers(client, "admin-absurd@realmail.co")

    assert client.get("/api/admin/purchases?days=0", headers=headers).status_code == 422
    assert client.get("/api/admin/purchases?days=9999", headers=headers).status_code == 422


# ---------- narrowing the user list to a period ----------
#
# Two different questions share one control, so which one is being asked has
# to be explicit: a list quietly answering the other looks like customers
# have gone missing.

def _joined(db, email, when, *, tier=SubscriptionTier.free) -> User:
    user = _buyer(db, email, tier=tier)
    user.created_at = when.astimezone(timezone.utc)
    db.commit()
    return user


def test_joined_narrows_by_when_they_signed_up(client, db_session):
    headers = _admin_headers(client, "admin-joined@realmail.co")
    now = datetime.now(timezone.utc)
    _joined(db_session, "newcomer@realmail.co", now)
    _joined(db_session, "veteran@realmail.co", now - timedelta(days=40))

    rows = client.get("/api/admin/users?days=7&dated_by=joined", headers=headers).json()
    emails = [u["email"] for u in rows]

    assert "newcomer@realmail.co" in emails
    assert "veteran@realmail.co" not in emails


def test_bought_narrows_by_when_they_paid_not_when_they_joined(client, db_session):
    """Someone who signed up months ago and paid this week is this week's
    revenue. A range on the signup date would hide them."""
    headers = _admin_headers(client, "admin-bought@realmail.co")
    now = datetime.now(timezone.utc)
    old_timer = _joined(db_session, "loyal@realmail.co", now - timedelta(days=90))
    _dated_sale(db_session, old_timer, "pack:bulk", 9_000_000, now)
    lapsed = _joined(db_session, "quiet@realmail.co", now - timedelta(days=90))
    _dated_sale(db_session, lapsed, "pack:taste", 200_000, now - timedelta(days=60))

    rows = client.get("/api/admin/users?days=7&dated_by=bought", headers=headers).json()
    emails = [u["email"] for u in rows]

    assert "loyal@realmail.co" in emails
    assert "quiet@realmail.co" not in emails


def test_the_two_questions_give_different_answers(client, db_session):
    """If they ever agreed, one of them would be pointless and the control
    would be lying about having two settings."""
    headers = _admin_headers(client, "admin-both@realmail.co")
    now = datetime.now(timezone.utc)
    veteran = _joined(db_session, "veteran-buyer@realmail.co", now - timedelta(days=90))
    _dated_sale(db_session, veteran, "pack:starter", 800_000, now)
    _joined(db_session, "fresh-freeloader@realmail.co", now)

    joined = client.get("/api/admin/users?days=7&dated_by=joined", headers=headers).json()
    bought = client.get("/api/admin/users?days=7&dated_by=bought", headers=headers).json()

    assert "fresh-freeloader@realmail.co" in [u["email"] for u in joined]
    assert "fresh-freeloader@realmail.co" not in [u["email"] for u in bought]
    assert "veteran-buyer@realmail.co" in [u["email"] for u in bought]
    assert "veteran-buyer@realmail.co" not in [u["email"] for u in joined]


def test_a_period_combines_with_the_paid_filter(client, db_session):
    """"How many of last week's signups have bought anything" is the
    question an ad is judged on, and it needs both at once."""
    headers = _admin_headers(client, "admin-combo@realmail.co")
    now = datetime.now(timezone.utc)
    converted = _joined(db_session, "converted@realmail.co", now)
    _dated_sale(db_session, converted, "pack:taste", 200_000, now)
    _joined(db_session, "browsing@realmail.co", now)

    rows = client.get("/api/admin/users?days=7&paid=true", headers=headers).json()

    assert [u["email"] for u in rows] == ["converted@realmail.co"]


def test_the_users_period_uses_the_same_day_boundaries_as_the_sales(client, monkeypatch):
    """One page, one definition of a day — counted in Lagos, where the
    business is, not UTC, where the server is.

    Asserted by watching the shared boundary function get called, because
    the endpoint reads the clock itself and there is no way to hand it a
    time from out here. A test that merely placed a user near midnight and
    checked they were excluded would pass on UTC days too, which is how a
    timezone bug survives a green suite.
    """
    headers = _admin_headers(client, "admin-tz@realmail.co")
    calls = []
    real = growth.reporting_window_start
    monkeypatch.setattr(
        growth, "reporting_window_start",
        lambda days, now=None: calls.append(days) or real(days, now),
    )

    client.get("/api/admin/users?days=7", headers=headers)

    assert calls == [7]


def test_an_unknown_date_field_is_refused(client):
    headers = _admin_headers(client, "admin-badfield@realmail.co")

    resp = client.get("/api/admin/users?days=7&dated_by=invented", headers=headers)

    assert resp.status_code == 422
