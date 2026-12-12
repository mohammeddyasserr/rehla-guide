import os
from typing import Optional
from datetime import datetime
from sqlalchemy import func,select
from database import SessionLocal
from models.place import Place
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import json
import time

from agent.tools import currency as currency_tools



def knapsack_optimizer(
    places: list[dict],
    remaining_budget: Decimal
) -> dict:
    """
    Select the maximum number of optional places
    within the remaining budget.

    Tie-breaker:
    If multiple combinations have the same number
    of places, choose the cheapest combination.
    """

    remaining_budget = Decimal(str(remaining_budget))

    if remaining_budget < 0:
        return {
            "included_places": [],
            "excluded_places": places,
            "total_cost": Decimal("0")
        }

    # DP state:
    # dp[cost] = best combination at this cost
    #
    # Best means:
    # 1. Maximum number of places
    # 2. Minimum total cost

    dp = {
        Decimal("0"): []
    }

    for place in places:

        if place.get("total_cost") is None:
            # Unknown prices are handled by the caller; they are never a zero
            # cost here because that would silently understate the budget.
            continue

        cost = Decimal(str(place["total_cost"]))

        if cost < 0:
            raise ValueError("Place cost cannot be negative.")

        new_dp = dict(dp)

        for current_cost, selected in dp.items():

            new_cost = current_cost + cost

            if new_cost > remaining_budget:
                continue

            candidate = selected + [place]

            existing = new_dp.get(new_cost)

            if existing is None or len(candidate) > len(existing):
                new_dp[new_cost] = candidate

        dp = new_dp

    # Find the combination with:
    # Maximum number of places
    # Minimum total cost

    best_cost, best_combination = min(
        dp.items(),
        key=lambda item: (
            -len(item[1]),
            item[0]
        )
    )

    selected_ids = {
        place["place_id"]
        for place in best_combination
    }

    excluded_places = [
        place for place in places
        if place["place_id"] not in selected_ids
    ]

    return {
        "included_places": best_combination,
        "excluded_places": excluded_places,
        "total_cost": best_cost
    }

def get_place_by_id(place_id: str):
    db = SessionLocal()

    try:
        place = (
            db.query(Place)
            .filter(
                Place.id == place_id,
                Place.is_active.is_(True)
            )
            .first()
        )

        if not place:
            return None

        return {
            "id": str(place.id),
            "name": place.name,
            "description": place.description,
            "city": place.city,
            "address": place.address,
            "category": place.category,
            "latitude": place.latitude,
            "longitude": place.longitude,
            "ticket_price": place.ticket_price,
            "opening_hours": place.opening_hours,
            "average_visit": place.average_visit,
        }

    finally:
        db.close()




def get_selected_places(selected_places: list[dict]) -> list[dict]:
    """Fetch selected active places and preserve user priorities.

    Duplicate place IDs are collapsed (``must_visit`` wins over ``optional``)
    so a place can never be counted twice by the budget optimizer.
    """

    priorities: dict[str, str] = {}
    ordered_ids: list[str] = []

    for item in selected_places:
        place_id = item.get("id")
        if not place_id:
            continue

        place_id = str(place_id)
        priority = item.get("priority", "optional")

        if place_id not in priorities:
            ordered_ids.append(place_id)
            priorities[place_id] = priority
        elif priority == "must_visit":
            priorities[place_id] = "must_visit"

    if not ordered_ids:
        return []

    db = SessionLocal()

    try:
        stmt = select(Place).where(
            Place.id.in_(ordered_ids),
            Place.is_active.is_(True)
        )

        places = db.execute(stmt).scalars().all()

        places_by_id = {
            str(place.id): place
            for place in places
        }

        result = []

        for place_id in ordered_ids:
            place = places_by_id.get(place_id)

            if not place:
                continue

            result.append({
                "id": str(place.id),
                "name": place.name,
                "name_ar": getattr(place, "name_ar", None),
                "external_id": getattr(place, "external_id", None),
                "ticket_price": place.ticket_price,
                "average_visit": place.average_visit,
                "price_status": getattr(place, "price_status", "unknown"),
                "hours_status": getattr(place, "hours_status", "unknown"),
                "priority": priorities[place_id],
            })

        return result

    finally:
        db.close()


_NATIONALITY_ALIASES = {
    "egyptian": "egyptian",
    "egypt": "egyptian",
    "local": "egyptian",
    "resident": "egyptian",
    "foreigner": "foreigner",
    "foreign": "foreigner",
    "tourist": "foreigner",
    "non-egyptian": "foreigner",
    "non egyptian": "foreigner",
}


def normalize_nationality(value: str | None) -> str | None:
    """Map free-text nationality values onto the ticket-price keys."""
    if not value:
        return None
    key = " ".join(str(value).strip().casefold().split())
    return _NATIONALITY_ALIASES.get(key, key)


def calculate_place_cost(
    place: dict,
    travelers_count: int,
    children_count: int,
    nationality: str,
    target_currency: str
) -> dict:
    """Calculate a place's ticket cost in the user's currency.

    Missing or conflicting prices never crash the whole budget and are never
    turned into a zero cost. The result always carries structured uncertainty:

    * ``total_cost`` is the sum of the prices that *are* known, or ``None``
      when no usable price exists at all.
    * ``priced`` is True only when every requested visitor has a known price.
    * ``unknown_components`` lists what could not be priced
      (``adult_price``, ``child_price``, ``currency_conversion``).
    * ``price_status`` is ``priced``, ``partial`` or ``unknown``.

    Programming errors (invalid counts or an unknown nationality) still raise,
    because they indicate a bug in the caller rather than missing tourism data.
    """

    if travelers_count < 1:
        raise ValueError("Travelers count must be at least 1")

    if children_count < 0 or children_count > travelers_count:
        raise ValueError("Invalid children count")

    if not target_currency:
        raise ValueError("Target currency is required")

    target_currency = target_currency.upper()
    adults_count = travelers_count - children_count

    ticket_prices = place.get("ticket_price") or {}
    if not isinstance(ticket_prices, dict):
        ticket_prices = {}

    nationality_key = normalize_nationality(nationality)
    if nationality_key is None:
        raise ValueError("Nationality is required")

    adult_key = f"{nationality_key}_adult"
    child_key = f"{nationality_key}_child"

    adult_ticket = ticket_prices.get(adult_key)
    child_ticket = ticket_prices.get(child_key)

    unknown_components: list[str] = []
    warnings: list[str] = []
    # Source amount and currency for every component that converted, so the
    # plan can also state the local (source) equivalent after conversion.
    native_prices: dict[str, tuple[Decimal, str]] = {}
    # The conversion quote is kept so the budget summary can show the same
    # rate, source, and date that produced every ticket cost.
    rate_quotes: list[dict] = []

    def convert_ticket(ticket: dict | None, component: str) -> Decimal | None:
        if not ticket:
            return None

        amount = ticket.get("amount")
        source_currency = ticket.get("currency")

        if amount is None:
            warnings.append(
                f"{place['name']}: {component} has no amount; it was not priced."
            )
            return None

        if not source_currency:
            warnings.append(
                f"{place['name']}: {component} has no currency; it was not priced."
            )
            return None

        source_currency = str(source_currency).upper()

        try:
            conversion = convert_currency(
                amount=Decimal(str(amount)),
                from_currency=source_currency,
                to_currency=target_currency,
            )
        except (ValueError, ArithmeticError, OSError) as exc:
            warnings.append(
                f"{place['name']}: could not convert {source_currency} to "
                f"{target_currency} ({exc}); the cost stays unknown."
            )
            return None

        native_prices[component] = (Decimal(str(amount)), source_currency)
        if isinstance(conversion.get("rate_quote"), dict):
            rate_quotes.append(conversion["rate_quote"])
        return Decimal(str(conversion["converted_amount"]))

    adult_price: Decimal | None = Decimal("0")
    if adults_count > 0:
        adult_price = convert_ticket(adult_ticket, "adult ticket")
        if adult_price is None:
            adult_price = None
            unknown_components.append("adult_price")
            if nationality_key == "egyptian" and any(
                key.startswith("foreigner_") for key in ticket_prices
            ):
                warnings.append(
                    f"{place['name']}: only foreign-visitor prices are "
                    "available, so the Egyptian adult price is unknown."
                )
            else:
                warnings.append(
                    f"{place['name']}: no {nationality_key} adult price is "
                    "available."
                )

    child_price: Decimal | None = Decimal("0")
    if children_count > 0:
        child_price = convert_ticket(child_ticket, "child ticket")
        if child_price is None:
            child_price = None
            unknown_components.append("child_price")
            warnings.append(
                f"{place['name']}: no {nationality_key} child price is "
                "available; no child cost was invented."
            )

    known_total = Decimal("0")
    has_any_price = False
    if adult_price is not None and adults_count > 0:
        known_total += adult_price * adults_count
        has_any_price = True
    if child_price is not None and children_count > 0:
        known_total += child_price * children_count
        has_any_price = True

    total_cost = str(known_total) if has_any_price else None
    priced = has_any_price and not unknown_components

    # The same known tickets expressed in their source currency. Ticket data is
    # stored in Egypt's local currency, so this lets the plan show the EGP
    # equivalent of a total quoted in the traveller's currency. Mixed source
    # currencies are left out rather than summed without a rate.
    native_total_cost = None
    native_currency = None
    native_currencies = {currency for _, currency in native_prices.values()}
    if has_any_price and len(native_currencies) == 1:
        native_currency = next(iter(native_currencies))
        native_total = Decimal("0")
        if "adult ticket" in native_prices and adults_count > 0:
            native_total += native_prices["adult ticket"][0] * adults_count
        if "child ticket" in native_prices and children_count > 0:
            native_total += native_prices["child ticket"][0] * children_count
        native_total_cost = str(native_total)

    return {
        "place_id": place["id"],
        "place_name": place["name"],
        "adults_count": adults_count,
        "children_count": children_count,
        "adult_unit_price": str(adult_price) if adult_price is not None else None,
        "child_unit_price": str(child_price) if child_price is not None else None,
        "total_cost": total_cost,
        "native_total_cost": native_total_cost,
        "native_currency": native_currency,
        "currency": target_currency,
        "rate_quote": rate_quotes[0] if rate_quotes else None,
        "priced": priced,
        "price_status": "priced" if priced else "partial" if has_any_price else "unknown",
        "unknown_components": list(unknown_components),
        "warnings": warnings,
    }





# Successful rates are reused for the process lifetime. A failed pair is
# remembered briefly so a plan with many places does not wait 10 seconds per
# ticket on the same unreachable service.
_RATE_CACHE: dict[tuple[str, str], Decimal] = {}
_RATE_FAILED_AT: dict[tuple[str, str], float] = {}
_RATE_FAILURE_TTL_S = 60.0


def get_exchange_rate(
    from_currency: str,
    to_currency: str
) -> Decimal:
    """Fetch exchange rate using Frankfurter API."""

    from_currency = from_currency.upper()
    to_currency = to_currency.upper()

    if from_currency == to_currency:
        return Decimal("1")

    key = (from_currency, to_currency)
    cached = _RATE_CACHE.get(key)
    if cached is not None:
        return cached

    failed_at = _RATE_FAILED_AT.get(key)
    if failed_at is not None and time.monotonic() - failed_at < _RATE_FAILURE_TTL_S:
        raise ValueError("Exchange rate service is temporarily unavailable.")

    url = (
        f"https://api.frankfurter.dev/v2/rate/"
        f"{from_currency}/{to_currency}"
    )

    request = Request(
        url,
        headers={"User-Agent": "RehlaGuide/1.0"}
    )

    try:
        with urlopen(request, timeout=10) as response:
            data = json.loads(response.read().decode("utf-8"))

        if not data.get("rate"):
            raise ValueError("Exchange rate not found.")

        rate = Decimal(str(data["rate"]))
        _RATE_CACHE[key] = rate
        _RATE_FAILED_AT.pop(key, None)
        return rate

    except HTTPError as e:
        _RATE_FAILED_AT[key] = time.monotonic()
        raise ValueError(
            f"Frankfurter API error: HTTP {e.code}"
        ) from e

    except URLError as e:
        _RATE_FAILED_AT[key] = time.monotonic()
        raise ValueError(
            "Could not connect to Frankfurter API."
        ) from e

    except (TimeoutError, OSError) as e:
        _RATE_FAILED_AT[key] = time.monotonic()
        # A slow or unreachable rate service must not take the whole plan down.
        # The caller treats a failed conversion as an unknown price instead.
        raise ValueError(
            "Could not reach the Frankfurter API in time."
        ) from e


def convert_currency(
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    exchange_rate: Decimal | None = None
) -> dict:
    """Convert with the shared arithmetic and attach rate metadata.

    A live rate is preferred. If the FX service cannot be reached, the
    configured approximate rate is used instead so a plan is never blocked by
    the rate service; the quote is marked ``approximate`` for the UI.
    """
    source = currency_tools.normalize_currency(from_currency)
    target = currency_tools.normalize_currency(to_currency)

    if exchange_rate is not None:
        return currency_tools.convert(
            amount,
            source,
            target,
            rate=exchange_rate,
            rate_quote=currency_tools.provided_quote(source, target, Decimal(str(exchange_rate))),
        )

    if source == target:
        return currency_tools.convert(amount, source, target)

    try:
        rate = get_exchange_rate(source, target)
    except (ValueError, ArithmeticError, OSError):
        # The plan still works with a clearly-labelled approximate rate.
        fallback = currency_tools.fallback_quote(source, target)
        return currency_tools.convert(
            amount,
            source,
            target,
            rate=Decimal(str(fallback["rate"])),
            rate_quote=fallback,
        )

    return currency_tools.convert(
        amount,
        source,
        target,
        rate=rate,
        rate_quote=currency_tools.live_quote(source, target, rate),
    )


def optimize_places(
    places: list[dict],
    budget: Decimal,
    currency: str
) -> tuple[bool, str | None, dict]:

    def dedupe(items: list[dict]) -> list[dict]:
        seen: set[str] = set()
        unique: list[dict] = []
        for item in items:
            place_id = str(item.get("place_id"))
            if place_id in seen:
                continue
            seen.add(place_id)
            unique.append(item)
        return unique

    must_visit = dedupe([
        p for p in places
        if p["priority"] == "must_visit"
    ])

    must_visit_ids = {str(p["place_id"]) for p in must_visit}

    # Never let a place that is already a must-visit be added again as optional.
    optional = dedupe([
        p for p in places
        if p["priority"] == "optional"
        and str(p["place_id"]) not in must_visit_ids
    ])

    def known_cost(place: dict) -> Decimal:
        value = place.get("total_cost")
        return Decimal(str(value)) if value is not None else Decimal("0")

    # Calculate required places cost from the prices that are actually known.
    required_cost = sum(
        (known_cost(p) for p in must_visit),
        Decimal("0")
    )

    remaining_budget = budget - required_cost

    # Must-visit places exceed budget
    if remaining_budget < 0:

        included = must_visit
        excluded = optional

        requires_user_decision = True

    else:

        # Only places with a known cost can be optimised. Places whose price is
        # unknown are kept out of the knapsack so they are never treated as
        # free; the caller reports them explicitly.
        optional_priced = [p for p in optional if p.get("total_cost") is not None]
        optional_unpriced = [p for p in optional if p.get("total_cost") is None]

        optional_result = knapsack_optimizer(
            optional_priced,
            remaining_budget
        )

        included = (
            must_visit
            + optional_result["included_places"]
        )

        excluded = optional_result["excluded_places"] + optional_unpriced

        requires_user_decision = False

    total_cost = sum(
        (known_cost(p) for p in included),
        Decimal("0")
    )

    summary = {
        "total_budget": float(budget),
        "currency": currency,

        "required_places_cost": float(required_cost),

        "estimated_total_cost": float(total_cost),

        "remaining_budget": float(budget - total_cost),

        "included_places": included,
        "excluded_places": excluded,

        "budget_status": (
            "over_budget"
            if total_cost > budget
            else "within_budget"
        )
    }

    decision_message = None
    if requires_user_decision:
        places_costs = "\n".join(
            f"- {place['place_name']}: {place['total_cost']} {currency}"
            for place in must_visit
        )
        decision_message = (
            f"Your must-visit places exceed your budget by "
            f"{float(total_cost - budget)} {currency}:\n"
            f"{places_costs}\n\n"
            f"Would you like to keep these places and increase your budget to {total_cost} {currency}? "
            "Reply 'keep' to accept, or tell me which place to remove or replace."
        )

    return requires_user_decision, decision_message, summary