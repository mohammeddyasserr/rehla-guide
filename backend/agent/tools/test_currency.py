"""G9: one conversion path, one quote, both currencies."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from agent.tools import currency
from agent.tools.budget import convert_currency


def test_identity_conversion_keeps_amount_and_currency() -> None:
    result = convert_currency(Decimal("120"), "EGP", "EGP")

    assert result["converted_amount"] == "120"
    assert result["target_currency"] == "EGP"
    assert result["rate_quote"]["source"] == "identity"
    assert result["rate_quote"]["rate"] == "1"


def test_live_rate_is_labelled_with_source_and_date() -> None:
    with patch("agent.tools.budget.get_exchange_rate", return_value=Decimal("12.5")):
        result = convert_currency(Decimal("10"), "SAR", "EGP")

    assert result["converted_amount"] == "125"
    assert result["rate_quote"]["source"] == "frankfurter"
    assert result["rate_quote"]["approximate"] is False
    assert result["rate_quote"]["from_currency"] == "SAR"
    assert result["rate_quote"]["to_currency"] == "EGP"
    assert result["rate_quote"]["date"]


def test_unreachable_rate_service_uses_approximate_fallback() -> None:
    with patch(
        "agent.tools.budget.get_exchange_rate",
        side_effect=ValueError("Could not connect to Frankfurter API."),
    ):
        result = convert_currency(Decimal("100"), "SAR", "EGP")

    # Configured fallback: 1 SAR = 12.80 EGP.
    assert result["converted_amount"] == "1280"
    assert result["rate_quote"]["source"] == "configured_fallback"
    assert result["rate_quote"]["approximate"] is True


def test_quote_can_be_inverted_without_fetching_again() -> None:
    forward = currency.live_quote("EGP", "SAR", Decimal("0.078125"))
    inverse = currency.invert_quote(forward)

    assert inverse is not None
    assert inverse["from_currency"] == "SAR"
    assert inverse["to_currency"] == "EGP"
    assert Decimal(inverse["rate"]) == Decimal("12.8")
    assert inverse["source"] == "frankfurter"


def test_convert_to_egp_uses_the_supplied_quote() -> None:
    quote = currency.quote(
        "SAR",
        "EGP",
        Decimal("12.8"),
        source="configured_fallback",
        approximate=True,
    )

    result = currency.convert_to_egp(Decimal("4.5"), "SAR", rate_quote=quote)

    assert result["converted_amount"] == "57.6"
    assert result["rate_quote"] == quote
