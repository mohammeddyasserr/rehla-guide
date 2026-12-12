"""One canonical money computation for the plan card, text summary, and PDF.

Every surface used to add up prices in a different place: the budget agent
summed every selected place (including places the scheduler later dropped),
the scheduler emitted per-day visit totals, and the validation agent wrote a
third set. Three sums meant three answers.

This module is the single source of truth. It takes the final trip plan
(scheduled stops only) plus the budget payload, and returns:

* per-visit per-person and group costs,
* per-day per-person and group totals,
* trip per-person and group totals,

with the invariant ``per_person * traveler_count == group`` exactly (money is
kept in Decimal and group figures are products of the displayed per-person
figure, not an independently rounded total).

Dropped or unselected places are never counted because only ``kind=place`` /
``kind=activity`` stops that actually appear in ``trip_plan.days`` are read.
Activities keep their existing rule: an activity price is never folded into
the confirmed ticket total.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from agent.tools import currency as currency_tools


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return None


def _money(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(Decimal("0.01"))


def _egp(
    value: Decimal | None,
    currency: str,
    rate_quote: dict[str, Any] | None,
) -> Decimal | None:
    if value is None or not currency or not isinstance(rate_quote, dict):
        return None
    try:
        converted = currency_tools.convert_to_egp(
            value, currency, rate_quote=rate_quote
        )["converted_amount"]
        return _money(_decimal(converted))
    except (ValueError, ArithmeticError):
        return None


def _traveler_count(budget_summary: dict[str, Any]) -> int:
    try:
        count = int(budget_summary.get("traveler_count") or 1)
    except (TypeError, ValueError):
        count = 1
    return max(1, count)


def _rate_quote(
    currency: str,
    budget_summary: dict[str, Any],
) -> dict[str, Any] | None:
    quote = budget_summary.get("rate_quote")
    if isinstance(quote, dict):
        return quote
    if not currency:
        return None
    if currency.upper() == currency_tools.LOCAL_CURRENCY:
        return currency_tools.identity_quote(currency)
    return currency_tools.fallback_quote(currency, currency_tools.LOCAL_CURRENCY)


def compute_totals(
    trip_plan: dict[str, Any] | None,
    budget_summary: dict[str, Any] | None,
) -> dict[str, Any]:
    """Return canonical per-visit, per-day, and trip totals."""
    trip_plan = trip_plan or {}
    budget_summary = budget_summary or {}
    currency = str(
        budget_summary.get("currency") or trip_plan.get("currency") or ""
    ).upper()
    rate_quote = _rate_quote(currency, budget_summary)
    travelers = _traveler_count(budget_summary)
    included = {
        str(place.get("place_id") or place.get("id")): place
        for place in budget_summary.get("included_places") or []
        if isinstance(place, dict)
    }

    days: list[dict[str, Any]] = []
    trip_per = Decimal("0.00")
    trip_known_group = Decimal("0.00")
    unknown_count = 0

    for index, day in enumerate(trip_plan.get("days") or [], start=1):
        if not isinstance(day, dict):
            continue
        visits: list[dict[str, Any]] = []
        day_per = Decimal("0.00")
        day_known_group = Decimal("0.00")
        day_unknown = 0
        for stop in day.get("stops") or []:
            if not isinstance(stop, dict):
                continue
            kind = str(stop.get("kind") or "place")
            if kind in {"transfer", "lunch"}:
                continue
            place_id = str(stop.get("place_id") or "")
            place = included.get(place_id, {})
            price_status = place.get("price_status") or "unknown"
            if kind == "activity":
                # An activity price is optional and never part of the confirmed
                # ticket total. A stored price is treated as per person.
                raw = _decimal(stop.get("price"))
                unit = _money(raw) if raw is not None else None
                if unit is None:
                    price_status = "unknown"
                    day_unknown += 1
                    unknown_count += 1
                else:
                    price_status = "unconfirmed"
            else:
                group_cost = _decimal(place.get("total_cost"))
                if group_cost is None:
                    unit = None
                    day_unknown += 1
                    unknown_count += 1
                else:
                    # The budget stores the group price. Divide by the exact
                    # traveler count, then rebuild the group figure from the
                    # displayed per-person amount so both always reconcile.
                    unit = _money(group_cost / Decimal(travelers))
                    price_status = place.get("price_status") or "priced"
            group = (
                _money(unit * Decimal(travelers)) if unit is not None else None
            )
            if unit is not None and kind != "activity":
                # Activity prices stay unconfirmed: they are shown but never
                # folded into a day or trip total.
                day_per += unit
                day_known_group += group or Decimal("0")
            visits.append(
                {
                    "place": stop.get("place_name") or place.get("place_name") or place_id,
                    "place_id": place_id,
                    "kind": kind,
                    "optional": bool(stop.get("optional")),
                    "cost": _money(unit),
                    "group_cost": group,
                    "cost_egp": _egp(unit, currency, rate_quote),
                    "group_cost_egp": _egp(group, currency, rate_quote),
                    "currency": currency,
                    "price_status": price_status,
                    "arrive": stop.get("arrive"),
                    "leave": stop.get("leave"),
                    "visit_duration_minutes": stop.get("visit_duration"),
                    "opening_status": stop.get("opening_status"),
                    "travel_from_prev_minutes": stop.get("travel_from_prev_min"),
                    "travel_source": stop.get("travel_source"),
                    "notes": stop.get("notes"),
                    "notes_ar": stop.get("notes_ar"),
                    "warnings": list(stop.get("warnings") or []),
                }
            )

        day_group = _money(day_per * Decimal(travelers))
        days.append(
            {
                "day": day.get("day", index),
                "date": day.get("date"),
                "start_time": day.get("start_time"),
                "end_time": day.get("end_time"),
                "lunch": day.get("lunch"),
                "item_count": day.get("item_count"),
                "base_city": day.get("base_city"),
                "travel_day": bool(day.get("travel_day")),
                "visits": visits,
                "day_total": _money(day_per),
                "day_total_group": day_group,
                "day_total_egp": _egp(day_per, currency, rate_quote),
                "day_total_group_egp": _egp(day_group, currency, rate_quote),
                "day_total_is_partial": day_unknown > 0,
                "warnings": list(day.get("warnings") or []),
            }
        )
        trip_per += day_per
        trip_known_group += day_known_group

    trip_group = _money(trip_per * Decimal(travelers))
    return {
        "currency": currency,
        "egp_currency": currency_tools.LOCAL_CURRENCY,
        "rate_quote": rate_quote,
        "price_basis": "per_person",
        "traveler_count": travelers,
        "days": days,
        # ``trip_total`` is the per-person sum, matching the per-person day
        # totals; the group figure is always a product of it.
        "trip_total": _money(trip_per),
        "trip_total_group": trip_group,
        "trip_total_known_group": _money(trip_known_group),
        # ``trip_total`` is per person, so its EGP mirror is per person too;
        # the group EGP figure below is the one the budget card shows.
        "trip_total_egp": _egp(trip_per, currency, rate_quote),
        "trip_total_group_egp": _egp(trip_group, currency, rate_quote),
        "per_person_total": _money(trip_per),
        "group_total": trip_group,
        "per_person_total_egp": _egp(trip_per, currency, rate_quote),
        "group_total_egp": _egp(trip_group, currency, rate_quote),
        "unknown_visit_count": unknown_count,
        "trip_total_is_partial": unknown_count > 0,
        "scheduled_place_ids": [
            visit["place_id"]
            for day in days
            for visit in day["visits"]
            if visit["kind"] == "place"
        ],
    }


def apply_totals_to_budget(
    totals: dict[str, Any],
    budget_summary: dict[str, Any] | None,
) -> dict[str, Any]:
    """Return a budget payload whose totals come from ``compute_totals``.

    Scheduled counts confirm the total; unknown scheduled visits make it
    partial. Dropped places are retained in ``unknown_costs`` for transparency
    but never added to the total.
    """
    updated = dict(budget_summary or {})
    scheduled = set(totals.get("scheduled_place_ids") or [])
    included = [
        place
        for place in updated.get("included_places") or []
        if isinstance(place, dict)
    ]
    updated["scheduled_place_ids"] = sorted(scheduled)
    updated["group_total"] = float(totals["group_total"] or 0)
    updated["per_person_total"] = float(totals["per_person_total"] or 0)
    updated["group_total_egp"] = float(totals["group_total_egp"] or 0)
    updated["per_person_total_egp"] = float(totals["per_person_total_egp"] or 0)
    # ``confirmed_total`` keeps its historical group meaning for the budget
    # card; the per-person figure is explicit next to it.
    updated["confirmed_total"] = float(totals["group_total"] or 0)
    updated["confirmed_total_egp"] = float(totals["group_total_egp"] or 0)
    updated["confirmed_total_per_person"] = float(totals["trip_total"] or 0)
    updated["estimated_total"] = float(totals["group_total"] or 0)
    updated["estimated_total_cost"] = float(totals["group_total"] or 0)
    updated["traveler_count"] = totals["traveler_count"]
    updated["price_complete"] = not totals["trip_total_is_partial"]
    included_unknown = [
        cost
        for cost in updated.get("unknown_costs") or []
        if str(cost.get("place_id")) in scheduled
    ]
    updated["unknown_costs"] = included_unknown
    limit = _decimal(updated.get("budget_limit"))
    group_total_egp = _decimal(totals.get("group_total_egp"))
    if limit is not None:
        gap = totals["group_total"] - limit
        updated["budget_gap"] = float(gap) if gap >= 0 else None
        updated["budget_remaining"] = float(-gap) if gap < 0 else None
        updated["over_budget"] = bool(gap > 0)
        # A budget in EGP always has an EGP figure, but a stale payload with a
        # limit and no currency must not crash the turn.
        if group_total_egp is not None:
            updated["budget_gap_egp"] = float(group_total_egp - limit) if gap >= 0 else None
            updated["budget_remaining_egp"] = float(limit - group_total_egp) if gap < 0 else None
    updated["totals_source"] = "scheduled_items"
    return updated


__all__ = ["apply_totals_to_budget", "compute_totals"]
