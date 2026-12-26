"""Whether the price on the page is the price Paystack takes.

PRO_PRICE and ELITE_PRICE decide what the pricing page prints. The charge
comes from the plan in the Paystack dashboard. Nothing compared them, so a
page quoting 75 beside a plan that takes 7,500 looks correct from every
screen in the product and is a chargeback the first time somebody reads
their bank statement.
"""

import httpx
import respx

from app.core.config import get_settings
from app.services.integration_checks import check_displayed_prices

settings = get_settings()


def _plan(amount_subunit: int, currency: str = "NGN"):
    return httpx.Response(200, json={"status": True, "data": {
        "amount": amount_subunit, "currency": currency, "name": "Plan",
    }})


def _configure(monkeypatch, pro: float, elite: float, currency: str = "NGN"):
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_PRO", "PLN_pro")
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_ELITE", "PLN_elite")
    monkeypatch.setattr(settings, "BILLING_CURRENCY", currency)
    monkeypatch.setattr(settings, "PRO_PRICE", pro)
    monkeypatch.setattr(settings, "ELITE_PRICE", elite)


@respx.mock
def test_matching_prices_pass(monkeypatch):
    _configure(monkeypatch, pro=7500, elite=25000)
    respx.get("https://api.paystack.co/plan/PLN_pro").mock(return_value=_plan(750000))
    respx.get("https://api.paystack.co/plan/PLN_elite").mock(return_value=_plan(2500000))

    result = check_displayed_prices()

    assert result.ok is True
    assert "7,500.00 NGN" in result.detail


@respx.mock
def test_a_page_quoting_less_than_the_card_is_charged_fails(monkeypatch):
    """The exact shape worth catching: 75 on the page, 7,500 on the card."""
    _configure(monkeypatch, pro=75, elite=25000)
    respx.get("https://api.paystack.co/plan/PLN_pro").mock(return_value=_plan(750000))
    respx.get("https://api.paystack.co/plan/PLN_elite").mock(return_value=_plan(2500000))

    result = check_displayed_prices()

    assert result.ok is False
    # Both numbers, so it is obvious which way round the mistake is.
    assert "the page says 75.00 NGN" in result.detail
    assert "Paystack charges 7,500.00 NGN" in result.detail
    assert "Elite" not in result.detail  # only the one that is wrong


@respx.mock
def test_a_currency_mismatch_fails_even_when_the_number_matches(monkeypatch):
    """7,500 naira and 7,500 dollars are the same number and not the same
    price."""
    _configure(monkeypatch, pro=7500, elite=25000, currency="NGN")
    respx.get("https://api.paystack.co/plan/PLN_pro").mock(return_value=_plan(750000, "USD"))
    respx.get("https://api.paystack.co/plan/PLN_elite").mock(return_value=_plan(2500000))

    assert check_displayed_prices().ok is False


@respx.mock
def test_an_unreachable_plan_is_reported_not_passed(monkeypatch):
    """A plan code that does not exist means nobody can subscribe at all,
    which must not read as healthy."""
    _configure(monkeypatch, pro=7500, elite=25000)
    respx.get("https://api.paystack.co/plan/PLN_pro").mock(
        return_value=httpx.Response(404, json={"status": False, "message": "Plan not found"})
    )

    result = check_displayed_prices()

    assert result.ok is False
    assert "Pro plan" in result.detail


def test_no_plans_configured_is_not_a_failure(monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_PRO", "")
    monkeypatch.setattr(settings, "PAYSTACK_PLAN_ELITE", "")

    result = check_displayed_prices()

    assert result.ok is None
    assert result.configured is False
