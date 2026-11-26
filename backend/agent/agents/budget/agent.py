import re
import traceback
from decimal import Decimal
from typing import Any

from agent.i18n import state_language, t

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
    return sum(
        (
            Decimal(str(place["total_cost"]))
            for place in calculated_places
            if place.get("priority") == "must_visit"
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
    currency = requirements.get("budget_currency")
    travelers_count = requirements.get("traveler_count")
    children_count = requirements.get("children_count")
    nationality = requirements.get("nationality")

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

        # Calculate ticket costs
        calculated_places = []

        for place in places:

            result = calculate_place_cost(
                place=place,
                travelers_count=travelers_count,
                children_count=children_count,
                nationality=nationality,
                target_currency=currency.upper()
            )

            result["priority"] = place["priority"]

            calculated_places.append(result)

        # The user may have accepted the previous over-budget question.
        # In that case, raise the budget to cover the must-visit places so the
        # plan can continue instead of asking the same question forever.
        effective_budget = Decimal(str(budget))
        required_cost = _must_visit_cost(calculated_places)
        if accepted_over_budget and required_cost > effective_budget:
            effective_budget = required_cost
            requirements = {
                **requirements,
                "budget_amount": float(effective_budget),
            }

        # Optimize places
        requires_user_decision, decision_message, budget_summary = optimize_places(
            places=calculated_places,
            budget=effective_budget,
            currency=currency.upper()
        )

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
