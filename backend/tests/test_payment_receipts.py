"""Whether a payment reached this server at all.

Twice now somebody has paid and their credits have not moved, and the
question "did Paystack call us?" has been unanswerable from this side. A
parked domain returns 200, so Paystack marks the delivery successful and
never retries — which looks exactly like a webhook that was never sent.
"""

import hashlib
import hmac
import json

from app.core.config import get_settings
from app.models.webhook_receipt import WebhookReceipt


def _signed(client, body: dict, *, secret: str | None = None):
    raw = json.dumps(body).encode()
    key = (secret or get_settings().PAYSTACK_SECRET_KEY or "").encode()
    return client.post(
        "/api/billing/webhook",
        content=raw,
        headers={
            "x-paystack-signature": hmac.new(key, raw, hashlib.sha512).hexdigest(),
            "content-type": "application/json",
        },
    )


def test_a_delivery_is_recorded_even_when_nothing_happens(client, db_session):
    """An event we do not handle still proves Paystack is reaching us."""
    _signed(client, {"event": "customeridentification.failed", "data": {"reference": "T1"}})

    receipt = db_session.query(WebhookReceipt).filter(WebhookReceipt.reference == "T1").one()
    assert receipt.event == "customeridentification.failed"
    assert receipt.signature_ok is True
    assert receipt.handled is True


def test_a_rejected_signature_still_leaves_a_trace(client, db_session):
    """A table that only holds the successes cannot answer the question it
    exists for. A wrong secret key looks identical to silence otherwise."""
    _signed(client, {"event": "charge.success", "data": {"reference": "T2"}}, secret="wrong-key")

    receipt = db_session.query(WebhookReceipt).filter(WebhookReceipt.reference == "T2").one()
    assert receipt.signature_ok is False
    assert receipt.handled is False
    assert "signature" in (receipt.note or "")


def test_a_body_that_is_not_json_is_recorded_too(client, db_session):
    client.post(
        "/api/billing/webhook",
        content=b"not json at all",
        headers={"x-paystack-signature": "x", "content-type": "application/json"},
    )

    assert db_session.query(WebhookReceipt).filter(WebhookReceipt.event == "unparseable").count() == 1


def test_the_check_says_plainly_when_nothing_ever_arrived(client, db_session, capsys):
    """This is the answer somebody needs at the moment their money is
    missing, not a count of zero."""
    import sys

    from app.scripts import check_payments

    argv = sys.argv
    sys.argv = ["check_payments"]
    try:
        check_payments.main()
    finally:
        sys.argv = argv

    out = capsys.readouterr().out
    assert "never received a payment webhook" in out
    assert "API Keys & Webhooks" in out


def test_a_missing_reference_names_the_likely_cause(client, db_session, capsys):
    import sys

    from app.scripts import check_payments

    argv = sys.argv
    sys.argv = ["check_payments", "--reference", "T-never-arrived"]
    try:
        check_payments.main()
    finally:
        sys.argv = argv

    out = capsys.readouterr().out
    assert "never delivered anything" in out
    assert "old domain" in out


def test_a_reference_that_arrived_shows_what_it_did(client, db_session, capsys):
    import sys

    from app.scripts import check_payments

    _signed(client, {"event": "charge.success", "data": {"reference": "T3"}})

    argv = sys.argv
    sys.argv = ["check_payments", "--reference", "T3"]
    try:
        check_payments.main()
    finally:
        sys.argv = argv

    out = capsys.readouterr().out
    assert "charge.success" in out
    assert "Nothing was granted" in out  # no metadata, so no credits — correctly
