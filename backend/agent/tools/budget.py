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
                "ticket_price": place.ticket_price,
                "average_visit": place.average_visit,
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
    """Calculate a place's ticket cost in the user's currency."""

    if travelers_count < 1:
        raise ValueError("Travelers count must be at least 1")

    if children_count < 0 or children_count > travelers_count:
        raise ValueError("Invalid children count")

    if not target_currency:
        raise ValueError("Target currency is required")

    target_currency = target_currency.upper()
    adults_count = travelers_count - children_count

    ticket_prices = place.get("ticket_price") or {}

    nationality_key = normalize_nationality(nationality)
    if nationality_key is None:
        raise ValueError("Nationality is required")

    adult_key = f"{nationality_key}_adult"
    child_key = f"{nationality_key}_child"

    adult_ticket = ticket_prices.get(adult_key)
    child_ticket = ticket_prices.get(child_key)

    if adults_count > 0 and not adult_ticket:
        raise ValueError(
            f"Missing adult price for {place['name']} "
            f"(nationality: {nationality_key})"
        )

    if children_count > 0 and not child_ticket:
        raise ValueError(
            f"Missing child price for {place['name']} "
            f"(nationality: {nationality_key})"
        )

    def convert_ticket(ticket: dict | None) -> Decimal:

        if not ticket:
            return Decimal("0")

        amount = ticket.get("amount")
        source_currency = ticket.get("currency")

        if amount is None:
            raise ValueError(f"Missing ticket amount for {place['name']}")

        if not source_currency:
            raise ValueError(f"Missing ticket currency for {place['name']}")

        source_currency = source_currency.upper()

        conversion = convert_currency(
            amount=Decimal(str(amount)),
            from_currency=source_currency,
            to_currency=target_currency
        )

        return Decimal(str(conversion["converted_amount"]))

    adult_price = convert_ticket(adult_ticket)
    child_price = convert_ticket(child_ticket)

    # Now all calculations use Decimal
    total_cost = (
        adult_price * adults_count
        + child_price * children_count
    )

    return {
        "place_id": place["id"],
        "place_name": place["name"],
        "adults_count": adults_count,
        "children_count": children_count,
        "adult_unit_price": str(adult_price),
        "child_unit_price": str(child_price),
        "total_cost": str(total_cost),
        "currency": target_currency
    }





def get_exchange_rate(
    from_currency: str,
    to_currency: str
) -> Decimal:
    """Fetch exchange rate using Frankfurter API."""

    from_currency = from_currency.upper()
    to_currency = to_currency.upper()

    if from_currency == to_currency:
        return Decimal("1")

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

        return Decimal(str(data["rate"]))

    except HTTPError as e:
        raise ValueError(
            f"Frankfurter API error: HTTP {e.code}"
        ) from e

    except URLError as e:
        raise ValueError(
            "Could not connect to Frankfurter API."
        ) from e


def convert_currency(
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    exchange_rate: Decimal | None = None
) -> dict:
    """Convert currency using a provided exchange rate."""

    amount = Decimal(str(amount))

    if amount < 0:
        raise ValueError("Amount cannot be negative.")

    if from_currency.upper() == to_currency.upper():
        rate = Decimal("1")
    else:
        rate = exchange_rate or get_exchange_rate(
            from_currency,
            to_currency
        )

    converted_amount = amount * rate

    return {
        "original_amount": str(amount),
        "original_currency": from_currency.upper(),
        "converted_amount": str(converted_amount),
        "target_currency": to_currency.upper(),
        "exchange_rate": str(rate)
    }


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

    # Calculate required places cost
    required_cost = sum(
        (Decimal(str(p["total_cost"])) for p in must_visit),
        Decimal("0")
    )

    remaining_budget = budget - required_cost

    # Must-visit places exceed budget
    if remaining_budget < 0:

        included = must_visit
        excluded = optional

        requires_user_decision = True

    else:

        optional_result = knapsack_optimizer(
            optional,
            remaining_budget
        )

        included = (
            must_visit
            + optional_result["included_places"]
        )

        excluded = optional_result["excluded_places"]

        requires_user_decision = False

    total_cost = sum(
        (Decimal(str(p["total_cost"])) for p in included),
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