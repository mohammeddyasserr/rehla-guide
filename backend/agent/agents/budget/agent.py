import re
import traceback
from decimal import Decimal
from typing import Any

from agent.i18n import state_language, t

from agent.tools import currency as currency_tools
from agent.tools.budget import (
    get_selected_places,
    calculate_place_cost,
    optimize_places
)


_ACCEPT_PATTERN = re.compile(
    r"\b(yes|yeah|yep|ok|okay|sure|keep|increase|accept|proceed|continue|"
    r"agree|fine|sounds good|go ahead|go for it|let'?s do it|do it|do that|"
    r"please do|absolutely|definitely|why not|yes please|of course|"
    r"all right|alright)\b",
    re.IGNORECASE,
)
_REJECT_PATTERN = re.compile(
    r"\b(no|not|never|don't|do not|remove|replace|reduce|lower|cancel|"
    r"stop|decline|without)\b",
    re.IGNORECASE,
)
_REJECT_PHRASES = (
    "same budget",
    "without increasing",
    "no increase",
    "keep the same",
    "keep it as is",
    "leave it",
    "as is",
    "don't change",
    "do not change",
    "don't increase",
    "do not increase",
)
_AR_ACCEPT = (
    "نعم", "موافق", "احتفظ", "زيادة", "استمر", "تمام",
    "ماشي", "اكمل", "أكمل", "وافق", "طيب",
)
_AR_REJECT = ("لا", "احذف", "استبدل", "قلل", "الغ", "إلغ", "توقف", "رفض")


def _message_content(message: Any) -> str:
    if isinstance(message, dict):
        content = message.get("content", "")
    else:
        content = getattr(message, "content", "")
    return content if isinstance(content, str) else str(content or "")


def _latest_user_message(messages: Any) -> str:
    for message in reversed(list(messages or [])):
        if isinstance(message, dict):
            role = message.get("role") or message.get("type")
        else:
            role = getattr(message, "type", None) or getattr(message, "role", None)
        if str(role or "").casefold() not in ("user", "human"):
            continue
        content = _message_content(message).strip()
        if content:
            return content
    return ""


def _is_budget_acceptance(text: str) -> bool:
    """Return True when the user agrees to keep must-visit places over budget."""
    normalized = " ".join(str(text or "").casefold().split())
    if not normalized:
        return False
    if any(phrase in normalized for phrase in _REJECT_PHRASES):
        return False
    if _REJECT_PATTERN.search(normalized):
        return False
    if any(token in normalized for token in _AR_REJECT):
        return False
    if _ACCEPT_PATTERN.search(normalized):
        return True
    return any(token in normalized for token in _AR_ACCEPT)


def _must_visit_cost(calculated_places: list[dict]) -> Decimal:
    """Cost of must-visit places whose price is known (unknown is not zero)."""
    return sum(
        (
            Decimal(str(place["total_cost"]))
            for place in calculated_places
            if place.get("priority") == "must_visit"
            and place.get("total_cost") is not None
        ),
        Decimal("0"),
    )


def _over_budget_message(lang, calculated_places, required_cost, budget, currency):
    """Translated version of `optimize_places`' over-budget question.

    Uses the same values: the must-visit costs, the excess over the budget,
    and the amount the budget must be raised to.
    """
    must_visit = []
    seen = set()
    for place in calculated_places:
        place_id = str(place.get("place_id"))
        if place.get("priority") == "must_visit" and place_id not in seen:
            seen.add(place_id)
            must_visit.append(place)
    lines = "\n".join(
        t(lang, "budget_place_line", name=place["place_name"], cost=place["total_cost"], currency=currency)
        for place in must_visit
    )
    return t(
        lang,
        "budget_over_must_visit",
        excess=float(required_cost - budget),
        currency=currency,
        places=lines,
        total=required_cost,
    )


def budget_agent(state):
    # 1. Get requirements from state
    selected_places = state.get("selected_places", [])

    requirements = state.get("trip_requirements", {})

    budget = requirements.get("budget_amount")
    currency = requirements.get("budget_currency") or "EGP"
    travelers_count = requirements.get("traveler_count")
    children_count = requirements.get("children_count")
    # No nationality means the traveller did not provide one; foreign-visitor
    # prices are the safe, stated default (see the budget warning below).
    nationality = requirements.get("nationality") or "foreigner"

    pending_decision = state.get("pending_budget_decision")
    if not isinstance(pending_decision, dict):
        pending_decision = None
    if pending_decision and currency and pending_decision.get("currency"):
        if str(pending_decision["currency"]).casefold() != str(currency).casefold():
            pending_decision = None
    accepted_over_budget = bool(pending_decision) and _is_budget_acceptance(
        _latest_user_message(state.get("messages"))
    )

    lang = state_language(state)

    def failed(error, message_key=None):
        # `error` is an English diagnostic; the response is translated. Known
        # failures use their own message; unexpected errors are only shown
        # verbatim to English users (as before).
        budget_result = {
            "status": "failed",
            "error": error
        }
        if lang == "en" or message_key is None:
            response = t(lang, "budget_failed", error=error)
        else:
            response = t(lang, message_key)
        return {
            "budget_summary": budget_result,
            "pending_budget_decision": None,
            "requires_user_input": True,
            "response": response,
            "agent_results": {
                "budget": budget_result
            }
        }

    
    try:
        # Fetch places from database
        places = get_selected_places(selected_places)

        if not selected_places:
            return failed(
                t("en", "budget_no_places_selected"),
                "budget_no_places_selected",
            )

        if not places:
            return failed(
                t("en", "budget_places_unavailable"),
                "budget_places_unavailable",
            )

        # Calculate ticket costs. Missing prices are recorded as unknown rather
        # than failing the whole plan or being treated as free.
        calculated_places = []
        priced_places = []
        unpriced_places = []

        for place in places:

            result = calculate_place_cost(
                place=place,
                travelers_count=travelers_count,
                children_count=children_count,
                nationality=nationality,
                target_currency=currency.upper()
            )

            result["priority"] = place["priority"]
            result["source_price_status"] = place.get("price_status")
            # Kept for Arabic plan text; the English name stays the canonical
            # identity used for validation.
            result["place_name_ar"] = place.get("name_ar")

            calculated_places.append(result)
            if result.get("total_cost") is None:
                unpriced_places.append(result)
            else:
                priced_places.append(result)

        # The user may have accepted the previous over-budget question.
        # In that case, raise the budget to cover the must-visit places so the
        # plan can continue instead of asking the same question forever.
        required_cost = _must_visit_cost(calculated_places)
        if budget is None:
            # A budget is optional. Without one there is nothing to optimise
            # against, so every selected place is included and the plan shows
            # the estimated total only.
            requires_user_decision = False
            decision_message = None
            budget_summary = {
                "currency": currency.upper(),
                "required_places_cost": float(required_cost),
                "included_places": list(calculated_places),
                "excluded_places": [],
                "budget_status": "no_budget",
            }
        else:
            effective_budget = Decimal(str(budget))
            if accepted_over_budget and required_cost > effective_budget:
                effective_budget = required_cost
                requirements = {
                    **requirements,
                    "budget_amount": float(effective_budget),
                }

            # Optimize only places with a known cost, then add the unpriced
            # places back (see below).
            requires_user_decision, decision_message, budget_summary = optimize_places(
                places=priced_places,
                budget=effective_budget,
                currency=currency.upper()
            )

        # The user selected unpriced places through explicit interests or as
        # must-visits, so silently dropping them produced near-empty itineraries
        # (for example one stop per day in Cairo). Their cost stays unknown and
        # the budget is marked partial; it is never counted as zero.
        must_visit_unpriced = [
            place for place in unpriced_places if place.get("priority") == "must_visit"
        ]
        optional_unpriced = [
            place for place in unpriced_places if place.get("priority") != "must_visit"
        ]

        included_ids = {
            str(place.get("place_id")) for place in budget_summary.get("included_places", [])
        }
        unpriced_to_include = [*must_visit_unpriced, *optional_unpriced]
        for place in unpriced_to_include:
            if str(place.get("place_id")) not in included_ids:
                budget_summary.setdefault("included_places", []).append(place)
                included_ids.add(str(place.get("place_id")))
        unpriced_ids = {
            str(place.get("place_id")) for place in unpriced_to_include
        }
        budget_summary["excluded_places"] = [
            place
            for place in budget_summary.get("excluded_places", [])
            if str(place.get("place_id")) not in unpriced_ids
        ]

        # Aggregate explicit uncertainty instead of hiding it in a total.
        budget_warnings: list[str] = []
        for place in calculated_places:
            budget_warnings.extend(place.get("warnings") or [])
        if unpriced_places:
            budget_warnings.append(
                f"{len(unpriced_places)} place(s) have no known ticket price; "
                "the trip total is partial."
            )
        if optional_unpriced:
            budget_warnings.append(
                "Places without a known ticket price are included in the itinerary "
                "but not in the total; their cost may be additional: "
                + ", ".join(place["place_name"] for place in optional_unpriced)
                + "."
            )
        if requirements.get("nationality_assumed"):
            budget_warnings.append(
                "Ticket prices use the foreign-visitor rate because no "
                "nationality was provided."
            )
        if budget is None:
            budget_warnings.append(
                "No budget was provided, so this plan shows the estimated total "
                "instead of a budget limit."
            )
        if requirements.get("start_date_assumed") and requirements.get("start_date"):
            budget_warnings.append(
                "No start date was provided, so the trip starts tomorrow "
                f"({requirements['start_date']})."
            )

        included_places = budget_summary.get("included_places", [])
        included_ids = {str(place.get("place_id")) for place in included_places}
        included_unpriced_ids = {
            str(place.get("place_id")) for place in unpriced_to_include
        }

        def _known_total(place_list) -> Decimal:
            return sum(
                (
                    Decimal(str(place["total_cost"]))
                    for place in place_list
                    if place.get("total_cost") is not None
                ),
                Decimal("0"),
            )

        estimated_total = _known_total(included_places)
        confirmed_total = sum(
            (
                Decimal(str(place["total_cost"]))
                for place in included_places
                if place.get("total_cost") is not None and place.get("priced")
            ),
            Decimal("0"),
        )

        # A budget is complete only when every place on the itinerary is fully
        # priced. Excluded optional places do not make the plan itself partial.
        price_complete = not included_unpriced_ids and all(
            place.get("priced", True)
            for place in included_places
            if place.get("total_cost") is not None
        )
        unknown_costs = [
            {
                "place_id": place.get("place_id"),
                "place_name": place.get("place_name"),
                "included": str(place.get("place_id")) in included_ids,
                "components": place.get("unknown_components") or ["ticket_price"],
                "warnings": place.get("warnings") or [],
            }
            for place in calculated_places
            if not place.get("priced", True)
        ]

        # One shared conversion supplies every dual-currency figure. The
        # per-place conversions used EGP -> user currency, so invert that quote
        # once for the user-currency -> EGP direction the plan displays.
        traveler_count = int(travelers_count or 1)
        conversion_quote = next(
            (
                place.get("rate_quote")
                for place in included_places
                if isinstance(place.get("rate_quote"), dict)
            ),
            None,
        )
        if currency.upper() == currency_tools.LOCAL_CURRENCY:
            rate_quote = currency_tools.identity_quote(currency)
        else:
            rate_quote = (
                currency_tools.invert_quote(conversion_quote)
                or currency_tools.fallback_quote(
                    currency, currency_tools.LOCAL_CURRENCY
                )
            )

        group_total = estimated_total
        group_total_egp = Decimal(
            currency_tools.convert_to_egp(
                group_total, currency, rate_quote=rate_quote
            )["converted_amount"]
        )
        confirmed_total_egp = Decimal(
            currency_tools.convert_to_egp(
                confirmed_total, currency, rate_quote=rate_quote
            )["converted_amount"]
        )
        per_person_total = currency_tools.round_money(
            group_total / traveler_count
        )
        per_person_total_egp = currency_tools.round_money(
            group_total_egp / traveler_count
        )

        budget_limit = Decimal(str(budget)) if budget is not None else None
        budget_gap = (
            group_total - budget_limit if budget_limit is not None else None
        )
        budget_remaining = (
            budget_limit - group_total if budget_limit is not None else None
        )
        budget_limit_egp = (
            Decimal(
                currency_tools.convert_to_egp(
                    budget_limit, currency, rate_quote=rate_quote
                )["converted_amount"]
            )
            if budget_limit is not None
            else None
        )
        budget_gap_egp = (
            Decimal(
                currency_tools.convert_to_egp(
                    budget_gap, currency, rate_quote=rate_quote
                )["converted_amount"]
            )
            if budget_gap is not None and budget_gap >= 0
            else None
        )
        budget_remaining_egp = (
            Decimal(
                currency_tools.convert_to_egp(
                    budget_remaining, currency, rate_quote=rate_quote
                )["converted_amount"]
            )
            if budget_remaining is not None and budget_remaining >= 0
            else None
        )

        budget_summary.update({
            "estimated_total": float(estimated_total),
            "confirmed_total": float(confirmed_total),
            "unknown_costs": unknown_costs,
            "price_complete": price_complete,
            "budget_warnings": budget_warnings,
            "priced_places": [place.get("place_id") for place in priced_places],
            "unpriced_places": [place.get("place_id") for place in unpriced_places],
            "price_basis": "per_person",
            "traveler_count": traveler_count,
            "children_count": int(children_count or 0),
            "group_total": float(group_total),
            "per_person_total": float(per_person_total),
            "group_total_egp": float(group_total_egp),
            "per_person_total_egp": float(per_person_total_egp),
            "confirmed_total_egp": float(confirmed_total_egp),
            "egp_currency": currency_tools.LOCAL_CURRENCY,
            "rate_quote": rate_quote,
            "budget_limit": float(budget_limit) if budget_limit is not None else None,
            "budget_limit_egp": float(budget_limit_egp) if budget_limit_egp is not None else None,
            "budget_gap": float(budget_gap) if budget_gap is not None else None,
            "budget_gap_egp": float(budget_gap_egp) if budget_gap_egp is not None else None,
            "budget_remaining": float(budget_remaining) if budget_remaining is not None else None,
            "budget_remaining_egp": float(budget_remaining_egp) if budget_remaining_egp is not None else None,
            "over_budget": bool(budget_gap is not None and budget_gap > 0),
            "excluded_costs": [
                "hotels",
                "food",
                "inter_city_transport",
                "activities_with_unknown_price",
            ],
            "assumptions": [
                "Ticket prices are per person in the requested currency.",
                "Hotels, food, inter-city transport, and activities with unknown "
                "prices are not included.",
            ],
        })
        budget_summary["estimated_total_cost"] = float(estimated_total)

        known_included = [
            place for place in included_places if place.get("total_cost") is not None
        ]
        if currency.upper() != currency_tools.LOCAL_CURRENCY and known_included:
            budget_summary["local_equivalent"] = {
                "amount": float(group_total_egp),
                "currency": currency_tools.LOCAL_CURRENCY,
            }

        if not price_complete:
            budget_summary["budget_status"] = "partial"

        if requires_user_decision:
            return {
                "trip_requirements": requirements,
                "pending_clarification": {"kind": "confirm"},
                "pending_budget_decision": {
                    "required_amount": float(required_cost),
                    "currency": currency.upper(),
                },
                "requires_user_input": True,
                "response": (
                    decision_message
                    if lang == "en"
                    else _over_budget_message(
                        lang, calculated_places, required_cost, effective_budget, currency.upper()
                    )
                ),
                "agent_results": {
                    "budget": {
                        "status": "failed",
                        "error": decision_message
                    }
                }
            }

        #  Return result
        return {
            "trip_requirements": requirements,
            "pending_budget_decision": None,
            "requires_user_input": False,
            "budget_summary": {
                "status": "success",
                **budget_summary
            },
            "agent_results": {
                "budget": {
                    "status": "success",
                }
            }
        }


    except Exception as e:

            traceback.print_exc()

            return failed(str(e))
