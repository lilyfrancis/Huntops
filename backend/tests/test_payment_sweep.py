"""Finding payments that were taken but never credited.

A webhook pointing at a domain you no longer serve leaves nothing on this
side: the parked page returns 200, Paystack marks the delivery successful
and never retries. Every payment in that window is paid on their side and
missing on ours, and nobody here knows which.
"""

import sys

import pytest

from app.models.user import User
from app.scripts import sweep_payments
from app.services import billing, paystack
from tests.conftest import register_user


def _paid(reference: str, email: str, credits: int = 20) -> dict:
    return {
        "status": "success",
        "reference": reference,
        "amount": 200000,
        "currency": "NGN",
        "customer": {"email": email},
        "metadata": {"credits": credits, "pack": "taste"},
    }


def _run(monkeypatch, transactions, *, dry_run=False):
    monkeypatch.setattr(
        paystack, "list_transactions",
        lambda page=1, per_page=100, status="success": transactions if page == 1 else [],
    )
    argv = sys.argv
    sys.argv = ["sweep_payments"] + (["--dry-run"] if dry_run else [])
    try:
        sweep_payments.main()
    finally:
        sys.argv = argv


def test_a_payment_never_credited_is_found_and_granted(client, db_session, monkeypatch, capsys):
    register_user(client, email="lost@realmail.co")
    before = db_session.query(User).filter(User.email == "lost@realmail.co").one().ai_credits

    _run(monkeypatch, [_paid("T-lost", "lost@realmail.co")])

    after = db_session.query(User).filter(User.email == "lost@realmail.co").one().ai_credits
    assert after == before + 20
    assert "granted +20 credits" in capsys.readouterr().out


def test_a_payment_already_credited_is_not_paid_twice(client, db_session, monkeypatch, capsys):
    """The sweep reads every successful payment, most of which worked. Paying
    those out again would be real money given away, every time it is run."""
    register_user(client, email="fine@realmail.co")
    user = db_session.query(User).filter(User.email == "fine@realmail.co").one()

    billing.process_webhook_event(db_session, {"event": "charge.success", "data": _paid("T-ok", "fine@realmail.co")})
    db_session.refresh(user)
    after_first = user.ai_credits

    _run(monkeypatch, [_paid("T-ok", "fine@realmail.co")])

    db_session.refresh(user)
    assert user.ai_credits == after_first
    assert "already credited" in capsys.readouterr().out


def test_a_dry_run_grants_nothing(client, db_session, monkeypatch, capsys):
    register_user(client, email="dry@realmail.co")
    user = db_session.query(User).filter(User.email == "dry@realmail.co").one()
    before = user.ai_credits

    _run(monkeypatch, [_paid("T-dry", "dry@realmail.co")], dry_run=True)

    db_session.refresh(user)
    assert user.ai_credits == before
    out = capsys.readouterr().out
    assert "WOULD GRANT" in out
    assert "nothing was granted" in out


def test_a_payment_with_no_account_here_is_reported_not_skipped(client, db_session, monkeypatch, capsys):
    """Usually a payment made under a different address from the account.
    Silently dropping it is how somebody stays uncredited for weeks."""
    _run(monkeypatch, [_paid("T-orphan", "stranger@realmail.co")])

    out = capsys.readouterr().out
    assert "no account for stranger@realmail.co" in out
    assert "1 with no account here" in out


def test_one_bad_payment_does_not_stop_the_sweep(client, db_session, monkeypatch, capsys):
    register_user(client, email="after@realmail.co")
    broken = _paid("T-broken", "after@realmail.co")
    broken["metadata"] = "not a dict at all"

    _run(monkeypatch, [broken, _paid("T-good", "after@realmail.co")])

    user = db_session.query(User).filter(User.email == "after@realmail.co").one()
    db_session.refresh(user)
    assert "granted +20 credits" in capsys.readouterr().out


@pytest.mark.parametrize("action_prefix", ["paystack_credits", "paystack_pass"])
def test_both_kinds_of_grant_count_as_already_paid(client, db_session, action_prefix):
    """A pass and a top-up are recorded under different actions. Asking only
    about one of them would pay the other out a second time."""
    from app.models.credit_ledger import CreditLedgerEntry

    buyer = register_user(client, email=f"{action_prefix}@realmail.co")
    user = db_session.query(User).filter(User.email == f"{action_prefix}@realmail.co").one()
    db_session.add(CreditLedgerEntry(
        user_id=user.id, amount=20, balance_after=user.ai_credits,
        action=f"{action_prefix}:T-either",
    ))
    db_session.commit()

    assert billing.already_granted(db_session, "T-either") is True
    assert billing.already_granted(db_session, "T-other") is False
