"""Which payment methods the checkout offers.

Unset, Paystack shows whatever the account has enabled in whatever order it
likes — and on a Nigerian account that leads with "Pay with Bank", a
direct-debit mandate asking for a bank login, a phone number and a BVN.
People close the page rather than hand that over to a product they signed up
to ten minutes ago, and the sale is lost before the price is even read.
"""

import httpx
import pytest
import respx

from app.core.config import get_settings
from app.services import paystack

settings = get_settings()
INIT = "https://api.paystack.co/transaction/initialize"


def _ok(url: str = "https://checkout.paystack.test/x"):
    return httpx.Response(200, json={"status": True, "data": {"authorization_url": url}})


@respx.mock
def test_a_one_off_top_up_offers_transfer_and_ussd_as_well_as_card():
    """bank_transfer is Paystack's own: a dedicated account number for that
    one payment, confirmed by webhook, so nobody reconciles anything by
    hand. USSD matters where plenty of people pay from a feature phone."""
    route = respx.post(INIT).mock(return_value=_ok())

    paystack.initialize_charge(
        email="a@example.com", amount=8000, callback_url="https://x.test/back", metadata={},
    )

    sent = route.calls.last.request.read().decode()
    assert '"channels"' in sent
    for channel in ("card", "bank_transfer", "ussd"):
        assert channel in sent


@respx.mock
def test_a_subscription_is_card_only():
    """Renewing needs an authorisation that can be charged again next month.
    A transfer and a USSD push cannot be; the only other option is the
    direct-debit mandate, which is the BVN flow this exists to avoid."""
    route = respx.post(INIT).mock(return_value=_ok())

    paystack.initialize_transaction(
        email="a@example.com", plan_code="PLN_x", callback_url="https://x.test/back", metadata={},
    )

    sent = route.calls.last.request.read().decode()
    assert '"card"' in sent
    assert "bank_transfer" not in sent
    assert "ussd" not in sent


@respx.mock
def test_a_channel_the_account_has_not_enabled_does_not_break_checkout():
    """Paystack rejects the whole request over one unknown channel. That is
    the right error for a typo and the wrong outcome for a customer: better
    the account's default methods than a page that will not open."""
    route = respx.post(INIT).mock(
        side_effect=[
            httpx.Response(400, json={"status": False, "message": "Channel ussd is not available"}),
            _ok("https://checkout.paystack.test/fallback"),
        ]
    )

    url = paystack.initialize_charge(
        email="a@example.com", amount=8000, callback_url="https://x.test/back", metadata={},
    )

    assert url == "https://checkout.paystack.test/fallback"
    assert route.call_count == 2
    # The retry drops channels entirely rather than guessing which one failed.
    assert "channels" not in route.calls.last.request.read().decode()


@respx.mock
def test_an_unrelated_failure_is_not_retried():
    """A bad key or a missing plan must surface, not be papered over by a
    second identical attempt that fails the same way at the same cost."""
    route = respx.post(INIT).mock(
        return_value=httpx.Response(401, json={"status": False, "message": "Invalid key"})
    )

    with pytest.raises(paystack.PaystackError):
        paystack.initialize_charge(
            email="a@example.com", amount=8000, callback_url="https://x.test/back", metadata={},
        )

    assert route.call_count == 1


def test_the_channels_are_configurable_without_a_deploy(monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_ONEOFF_CHANNELS", "card, bank_transfer , qr")

    assert settings.paystack_oneoff_channels == ["card", "bank_transfer", "qr"]
