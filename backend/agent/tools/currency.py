"""One place for currency conversion and exchange-rate metadata.

Every amount the planner shows in the traveller's currency is also shown in
Egyptian pounds (EGP). This module owns the arithmetic, the configured fallback
rates, and the quote metadata (rate, source, date, approximate flag) so the
budget agent, the validated plan response, and the frontend all describe the
same numbers.

The network lookup itself stays in :mod:`agent.tools.budget` (``get_exchange_rate``)
because that is where the existing retry/cache contract lives. This module is
deliberately dependency-free: it never performs I/O, which keeps tests
deterministic and lets callers decide whether a live rate is available.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

LOCAL_CURRENCY = "EGP"

# Configured fallback: how many EGP one unit of the currency buys. These are
# deliberately labelled approximate in the plan; they are only used when the
# live Frankfurter lookup is unavailable.
FALLBACK_RATES_TO_EGP: dict[str, Decimal] = {
    "EGP": Decimal("1"),
    "USD": Decimal("48.00"),
    "EUR": Decimal("52.00"),
    "GBP": Decimal("61.00"),
    "SAR": Decimal("12.80"),
    "AED": Decimal("13.10"),
    "KWD": Decimal("156.00"),
    "QAR": Decimal("13.20"),
    "BHD": Decimal("127.00"),
    "OMR": Decimal("125.00"),
    "JOD": Decimal("67.70"),
    "IQD": Decimal("0.037"),
    "LYD": Decimal("9.90"),
    "MAD": Decimal("4.80"),
    "TND": Decimal("15.50"),
    "DZD": Decimal("0.36"),
    "TRY": Decimal("1.40"),
    "JPY": Decimal("0.32"),
    "CNY": Decimal("6.70"),
    "INR": Decimal("0.57"),
    "RUB": Decimal("0.60"),
    "CAD": Decimal("35.00"),
    "AUD": Decimal("31.50"),
    "CHF": Decimal("54.00"),
    "SEK": Decimal("4.60"),
    "NOK": Decimal("4.40"),
    "DKK": Decimal("7.00"),
}

MONEY_QUANT = Decimal("0.01")
RATE_QUANT = Decimal("0.000001")


def normalize_currency(value: Any) -> str:
    return str(value or "").strip().upper()


def round_money(value: Decimal | str | int | float) -> Decimal:
    """Round a money value to two decimals using normal decimal rounding."""
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:  # pragma: no cover - defensive
        raise ValueError("Amount is not a valid number.") from exc
    if not parsed.is_finite():
        raise ValueError("Amount must be finite.")
    return parsed.quantize(MONEY_QUANT)


def money_text(value: Decimal | str | int | float) -> str:
    """Two-decimal rounding without trailing zeros ("160", "25.5")."""
    text = format(round_money(value), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _fallback_unit_rate(currency: str) -> Decimal:
    rate = FALLBACK_RATES_TO_EGP.get(currency)
    if rate is None:
        raise ValueError(f"No configured fallback rate for {currency}.")
    return rate


def fallback_rate(from_currency: str, to_currency: str) -> Decimal:
    """Cross rate from the configured EGP table (approximate)."""
    source = normalize_currency(from_currency)
    target = normalize_currency(to_currency)
    if not source or not target:
        raise ValueError("Both currencies are required.")
    if source == target:
        return Decimal("1")
    return _fallback_unit_rate(source) / _fallback_unit_rate(target)


def _rate_text(rate: Decimal) -> str:
    """A readable rate: at most six decimals, no trailing zeros.

    The live Frankfurter value can carry 30+ decimals. Users only need enough
    precision to verify the conversion; the arithmetic still uses the full
    value before this display rounding.
    """
    text = format(Decimal(str(rate)).quantize(RATE_QUANT), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def quote(
    from_currency: str,
    to_currency: str,
    rate: Decimal,
    *,
    source: str,
    approximate: bool,
    quote_date: str | None = None,
) -> dict[str, Any]:
    """Build the structured rate quote shared by the API and the UI."""
    source_currency = normalize_currency(from_currency)
    target_currency = normalize_currency(to_currency)
    return {
        "from_currency": source_currency,
        "to_currency": target_currency,
        "rate": _rate_text(Decimal(str(rate))),
        "source": source,
        "date": quote_date or date.today().isoformat(),
        "approximate": bool(approximate),
    }


def identity_quote(currency: str) -> dict[str, Any]:
    code = normalize_currency(currency) or LOCAL_CURRENCY
    return quote(code, code, Decimal("1"), source="identity", approximate=False)


def live_quote(from_currency: str, to_currency: str, rate: Decimal) -> dict[str, Any]:
    return quote(
        from_currency,
        to_currency,
        rate,
        source="frankfurter",
        approximate=False,
    )


def fallback_quote(from_currency: str, to_currency: str) -> dict[str, Any]:
    return quote(
        from_currency,
        to_currency,
        fallback_rate(from_currency, to_currency),
        source="configured_fallback",
        approximate=True,
    )


def provided_quote(from_currency: str, to_currency: str, rate: Decimal) -> dict[str, Any]:
    """Quote for a caller-supplied rate (for example a test double)."""
    source = normalize_currency(from_currency)
    target = normalize_currency(to_currency)
    if source == target:
        return identity_quote(source)
    return quote(source, target, rate, source="provided", approximate=False)


def invert_quote(value: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the same quote with from/to swapped and the rate inverted."""
    if not isinstance(value, dict):
        return None
    rate = value.get("rate")
    try:
        parsed = Decimal(str(rate))
    except (InvalidOperation, ValueError):
        return None
    if parsed <= 0:
        return None
    source = value.get("from_currency")
    target = value.get("to_currency")
    if not source or not target:
        return None
    return quote(
        target,
        source,
        Decimal("1") / parsed,
        source=str(value.get("source") or "provided"),
        approximate=bool(value.get("approximate")),
        quote_date=str(value.get("date") or "") or None,
    )


def convert(
    amount: Decimal | str | int | float,
    from_currency: str,
    to_currency: str,
    *,
    rate: Decimal | str | int | float | None = None,
    rate_quote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The single conversion function used by the whole backend.

    ``rate``/``rate_quote`` may be supplied by the caller (the budget agent
    already fetched a live rate). When neither is supplied, the configured
    approximate fallback is used so a plan never fails only because the FX
    service is down.
    """
    source = normalize_currency(from_currency)
    target = normalize_currency(to_currency)
    if not source or not target:
        raise ValueError("Both currencies are required.")

    try:
        parsed_amount = Decimal(str(amount))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Amount is not a valid number.") from exc
    if not parsed_amount.is_finite():
        raise ValueError("Amount must be finite.")
    if parsed_amount < 0:
        raise ValueError("Amount cannot be negative.")

    if source == target:
        active_quote = identity_quote(source)
        active_rate = Decimal("1")
    else:
        active_quote = dict(rate_quote) if isinstance(rate_quote, dict) else None
        if rate is not None:
            active_rate = Decimal(str(rate))
        elif active_quote and active_quote.get("rate") is not None:
            active_rate = Decimal(str(active_quote["rate"]))
        else:
            active_quote = fallback_quote(source, target)
            active_rate = Decimal(str(active_quote["rate"]))
        if active_quote is None:
            active_quote = provided_quote(source, target, active_rate)

    converted = parsed_amount * active_rate
    return {
        "original_amount": format(parsed_amount, "f"),
        "original_currency": source,
        "converted_amount": money_text(converted),
        "target_currency": target,
        "exchange_rate": format(active_rate, "f"),
        "rate_quote": active_quote,
    }


def convert_to_egp(
    amount: Decimal | str | int | float,
    currency: str,
    rate_quote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert an amount in ``currency`` to EGP using a caller-supplied quote."""
    code = normalize_currency(currency) or LOCAL_CURRENCY
    return convert(amount, code, LOCAL_CURRENCY, rate_quote=rate_quote)


__all__ = [
    "FALLBACK_RATES_TO_EGP",
    "LOCAL_CURRENCY",
    "convert",
    "convert_to_egp",
    "fallback_quote",
    "fallback_rate",
    "identity_quote",
    "invert_quote",
    "live_quote",
    "money_text",
    "normalize_currency",
    "provided_quote",
    "quote",
    "round_money",
]
