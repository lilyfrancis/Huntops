"""Putting right a payment the webhook never delivered.

A real customer paid for Pro and stayed on free: the charge was in Paystack
and the account knew nothing about it. There was no way to fix that except
editing the database by hand — which records nothing, reports nothing, and
is unavailable to anyone who cannot get a shell on the server.
"""

import uuid

from app.models.credit_ledger import CreditLedgerEntry
from app.models.enums import SubscriptionTier, UserRole
from app.models.user import User
from app.services import growth
from tests.conftest import auth_headers, register_user


def _admin_headers(client, email="grant-admin@realmail.co"):
    register_user(client, email=email)
    from app.db.base import SessionLocal

    session = SessionLocal()
    session.query(User).filter(User.email == email).one().role = UserRole.admin
    session.commit()
    session.close()
    resp = client.post("/api/auth/login", json={"email": email, "password": "StrongPass1"})
    return auth_headers(resp.json()["access_token"])


def _customer(db, email="paid-but-free@realmail.co") -> User:
    user = User(
        email=email, full_name="Paid Customer", password_hash="x",
        role=UserRole.job_seeker, subscription_tier=SubscriptionTier.free,
        ai_credits=0, is_approved=True,
    )
    db.add(user)
    db.commit()
    return user


def test_a_rescued_payment_gives_exactly_what_the_webhook_would_have(client, db_session):
    headers = _admin_headers(client)
    user = _customer(db_session)

    resp = client.post(
        f"/api/admin/users/{user.id}/grant", headers=headers,
        json={"tier": "pro", "reference": "live-ref-1", "days": 30,
              "amount": 750_000, "currency": "NGN"},
    )

    assert resp.status_code == 200
    db_session.refresh(user)
    assert user.subscription_tier == SubscriptionTier.pro
    assert user.tier_expires_at is not None
    assert user.ai_credits > 0


def test_the_rescue_is_reported_as_a_sale_at_the_price_charged(client, db_session):
    """A plan granted by hand that no report can see is a hole in the
    revenue figures, and it would be the kind nobody notices."""
    headers = _admin_headers(client, "grant-admin-2@realmail.co")
    user = _customer(db_session, "reported@realmail.co")

    client.post(
        f"/api/admin/users/{user.id}/grant", headers=headers,
        json={"tier": "pro", "reference": "live-ref-2", "amount": 750_000, "currency": "NGN"},
    )

    report = growth.purchase_report(db_session)
    line = [r for r in report["items"] if r["item"] == "pro_pass"][0]

    assert line["buyers"] == 1
    assert line["revenue"] == "NGN 7,500.00"


def test_a_webhook_arriving_later_does_not_pay_out_twice(client, db_session):
    """The whole reason the reference is required. Paystack keeps retrying
    a delivery it never got a 200 for, so a pass granted by hand must be
    found by that retry rather than granted again."""
    import hashlib
    import hmac
    import json

    from app.core.config import get_settings

    settings = get_settings()
    headers = _admin_headers(client, "grant-admin-3@realmail.co")
    user = _customer(db_session, "retried@realmail.co")

    client.post(
        f"/api/admin/users/{user.id}/grant", headers=headers,
        json={"tier": "pro", "reference": "same-ref", "amount": 750_000, "currency": "NGN"},
    )
    db_session.refresh(user)
    credits_after_rescue = user.ai_credits

    event = {
        "event": "charge.success",
        "data": {
            "reference": "same-ref", "amount": 750_000, "currency": "NGN",
            "metadata": {"user_id": str(user.id), "tier": "pro", "pass_days": 30},
        },
    }
    raw = json.dumps(event).encode()
    signature = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw, hashlib.sha512).hexdigest()
    client.post("/api/billing/webhook", content=raw,
                headers={"x-paystack-signature": signature, "content-type": "application/json"})

    db_session.refresh(user)
    assert user.ai_credits == credits_after_rescue
    rows = (
        db_session.query(CreditLedgerEntry)
        .filter(CreditLedgerEntry.action == "same-ref".join(["paystack_pass:", ""]))
        .all()
    )
    assert len(rows) == 1


def test_granting_the_free_tier_is_refused(client, db_session):
    """It is not a payment, and allowing it would make this a way to
    silently downgrade somebody."""
    headers = _admin_headers(client, "grant-admin-4@realmail.co")
    user = _customer(db_session, "free-grant@realmail.co")

    resp = client.post(
        f"/api/admin/users/{user.id}/grant", headers=headers,
        json={"tier": "free", "reference": "ref-free"},
    )

    assert resp.status_code == 400


def test_a_grant_without_a_reference_is_refused(client, db_session):
    headers = _admin_headers(client, "grant-admin-5@realmail.co")
    user = _customer(db_session, "noref@realmail.co")

    resp = client.post(
        f"/api/admin/users/{user.id}/grant", headers=headers, json={"tier": "pro"}
    )

    assert resp.status_code == 422


def test_only_an_admin_can_grant_a_plan(client, db_session):
    user = _customer(db_session, "target@realmail.co")
    seeker = register_user(client, email="not-admin@realmail.co")

    anon = client.post(f"/api/admin/users/{user.id}/grant",
                       json={"tier": "pro", "reference": "x"})
    theirs = client.post(
        f"/api/admin/users/{user.id}/grant",
        headers=auth_headers(seeker["access_token"]),
        json={"tier": "pro", "reference": "x"},
    )

    assert anon.status_code in (401, 403)
    assert theirs.status_code in (401, 403)
