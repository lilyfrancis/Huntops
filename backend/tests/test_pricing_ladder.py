"""Whether subscribing is actually cheaper per credit than topping up.

The packs, the plan prices and the plan grants are four separate settings
and nothing compared them. They drifted into a state where Pro cost 75 a
credit against 35 for the largest pack — so the cheapest way to use the
product was never to subscribe — while the wallet told people a plan was
the better rate. Nobody noticed for months, because every screen was
individually correct.
"""

import pytest

from app.core.config import get_settings
from app.services.integration_checks import check_pricing_ladder

settings = get_settings()


@pytest.fixture
def pricing(monkeypatch):
    def _set(packs: str, pro_price: float, pro_credits: int, elite_price: float, elite_credits: int):
        monkeypatch.setattr(settings, "CREDIT_PACKS", packs)
        monkeypatch.setattr(settings, "PRO_PRICE", pro_price)
        monkeypatch.setattr(settings, "PRO_TIER_CREDITS", pro_credits)
        monkeypatch.setattr(settings, "ELITE_PRICE", elite_price)
        monkeypatch.setattr(settings, "ELITE_TIER_CREDITS", elite_credits)
    return _set


def test_a_pack_undercutting_a_plan_is_caught(pricing):
    """Not a hypothetical. The billing page displayed "100 credits" and "500
    credits" as hardcoded prose while the config granted 300 and 1,000 — so
    reading the screen rather than the settings gives exactly these numbers,
    and they are the shape this check exists to catch."""
    pricing("starter:100:5000,plus:250:11000,pro:600:24000,bulk:1500:52500",
            7500, 100, 25000, 500)

    result = check_pricing_ladder()

    assert result.ok is False
    assert "no reason to subscribe" in result.detail
    # Names both offenders, so it is actionable rather than merely alarming.
    assert "Pro at 75.00" in result.detail and "Elite at 50.00" in result.detail


def test_the_shipped_ladder_passes(pricing):
    """Packs 80 down to 60, Pro 25, Elite 20.83."""
    pricing("starter:100:8000,plus:250:17500,pro:600:39000,bulk:1500:90000",
            7500, 300, 25000, 1200)

    result = check_pricing_ladder()

    assert result.ok is True
    assert "Plans lead" in result.detail


def test_a_plan_merely_tying_the_best_pack_is_not_good_enough(pricing):
    """Equal rates give somebody no reason to commit to a month, which is
    the whole point of a subscription."""
    pricing("bulk:1000:50000", 7500, 300, 25000, 500)  # pack 50, Elite 50

    assert check_pricing_ladder().ok is False


def test_nothing_to_compare_is_not_a_failure(pricing):
    """An install with no packs configured is not misconfigured, and a red
    cross beside it would send somebody looking for a fault."""
    pricing("", 7500, 300, 25000, 1200)

    result = check_pricing_ladder()

    assert result.ok is None
    assert result.configured is False


def test_a_malformed_pack_does_not_crash_the_check(pricing):
    """A typo in an env var should cost one pack on a pricing page, not the
    admin health screen."""
    pricing("broken,starter:100:8000", 7500, 300, 25000, 1200)

    assert check_pricing_ladder().ok is True


def test_the_check_is_on_the_admin_health_page(pricing):
    from app.services.integration_checks import CHECKS

    assert "pricing" in CHECKS
