"""Collector Agent: collect and merge trip requirements."""

from __future__ import annotations

import logging
import math
import re
from datetime import date
from typing import Any

from agent.i18n import state_language, t
from agent.tools.maps_tools import geocode_location

from pydantic import BaseModel


logger = logging.getLogger(__name__)


class TripRequirements(BaseModel):
    destination: str | None = None
    start_date: str | None = None
    duration_days: int | None = None
    traveler_count: int | None = None
    children_count: int | None = None
    interests: list[str] | None = None
    must_visit_places: list[str] | None = None
    budget_amount: float | None = None
    budget_currency: str | None = None
    starting_point: str | None = None
    nationality: str | None = None


_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_exact_iso_date(value: Any) -> bool:
    if not isinstance(value, str) or not _ISO_DATE_PATTERN.fullmatch(value.strip()):
        return False
    try:
        date.fromisoformat(value.strip())
    except ValueError:
        return False
    return True


def _clean_updates(trip_updates: Any) -> dict[str, Any]:
    """Keep only explicitly provided, well-formed requirement updates.

    Never guess: a start date that is not an exact ISO day (for example
    "March" or "2027-03") is dropped so the field stays missing.
    """
    if not isinstance(trip_updates, dict):
        return {}
    known = set(TripRequirements.model_fields)
    updates = {
        key: value
        for key, value in trip_updates.items()
        if key in known and value is not None
    }
    if "start_date" in updates:
        if _is_exact_iso_date(updates["start_date"]):
            updates["start_date"] = updates["start_date"].strip()
        else:
            logger.info("Dropping non-exact start_date update: %r", updates["start_date"])
            updates.pop("start_date")
    return updates


def _normalized_text(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _same_place(previous_name: Any, new_name: Any) -> bool:
    """True when a new place string still refers to the resolved place."""
    previous = _normalized_text(previous_name)
    new = _normalized_text(new_name)
    if not previous or not new:
        return False
    return (
        previous == new
        or previous.startswith(new + ",")
        or new.startswith(previous + ",")
    )


def _missing_requirements(requirements: dict[str, Any]) -> list[str]:
    """Deterministically identify information needed before trip planning."""
    missing: list[str] = []
    if not requirements.get("destination"):
        missing.append("destination")
    if not requirements.get("starting_point"):
        missing.append("starting_point")
    if not requirements.get("duration_days") :
        missing.append("duration_days")
    if not requirements.get("start_date"):
        missing.append("start_date")

    for field in (
        "traveler_count",
        "nationality",
        "budget_amount",
        "budget_currency",
    ):
        value = requirements.get(field)
        if value is None or value == "":
            missing.append(field)

    # An empty interests list means the user explicitly has no preferences;
    # only an unknown (None) value still needs to be asked about.
    interests = requirements.get("interests")
    if interests is None or interests == "":
        missing.append("interests")
    return missing


def _validate_requirements(requirements: dict[str, Any]) -> list[str]:
    """Return deterministic validation error codes for provided numeric requirements.

    Codes are translated with `agent.i18n.t(lang, "invalid." + code)`.
    """
    errors: list[str] = []
    budget = requirements.get("budget_amount")
    if budget is not None:
        if isinstance(budget, bool) or not isinstance(budget, (int, float)):
            errors.append("budget_not_number")
        elif isinstance(budget, float) and not math.isfinite(budget):
            errors.append("budget_not_finite")
        elif budget < 0:
            errors.append("budget_negative")

    travelers = requirements.get("traveler_count")
    travelers_valid = isinstance(travelers, int) and not isinstance(travelers, bool)
    if travelers is not None:
        if not travelers_valid:
            errors.append("travelers_not_whole")
        elif travelers < 1:
            errors.append("travelers_min")

    children = requirements.get("children_count")
    children_valid = isinstance(children, int) and not isinstance(children, bool)
    if children is not None:
        if not children_valid:
            errors.append("children_not_whole")
        elif children < 0:
            errors.append("children_negative")

    if travelers_valid and children_valid and children > travelers:
        errors.append("children_exceed")

    return errors


def _clarification_message(missing: list[str], lang: str = "en") -> str:
    return " ".join(t(lang, f"ask.{field}") for field in missing)


def create_collector_agent(groq_client: Any = None):
    """Build the Collector node.

    The orchestrator interprets the user message once and stores the explicit
    `trip_updates`; the collector only merges and validates them, so it makes
    no LLM call. `groq_client` is accepted for graph-wiring compatibility.
    """
    def collector_agent(state: dict[str, Any]) -> dict[str, Any]:
        return _collector_agent(state)

    return collector_agent


def _collector_agent(state: dict[str, Any]) -> dict[str, Any]:
    """Merge trip updates and ask for required details that are missing.

    The node returns `requires_user_input=True` and a `clarification_prompt`
    while required details are missing. It never writes `response`; the
    response composer combines the clarification with any other output.
    """
    lang = state_language(state)
    requirements = dict(state.get("trip_requirements") or {})
    updated = _clean_updates(state.get("trip_updates"))

    # Keep already-resolved coordinates when the update repeats the same place.
    previous_start = requirements.get("starting_point")
    new_start = updated.get("starting_point")
    if (
        isinstance(previous_start, dict)
        and isinstance(new_start, str)
        and _same_place(previous_start.get("name"), new_start)
    ):
        updated.pop("starting_point", None)

    requirements = {
        **requirements,
        **updated,
    }

    # Children are optional: default to zero so the collector never loops on
    # "How many children?".
    if requirements.get("children_count") is None:
        requirements["children_count"] = 0

    starting_point = requirements.get("starting_point")
    if isinstance(starting_point, str) and starting_point.strip():
        try:
            resolved = geocode_location(
                starting_point.strip(),
                context=requirements.get("destination"),
            )
            requirements["starting_point"] = resolved
        except (ValueError, RuntimeError) as exc:
            missing = _missing_requirements(requirements)
            if isinstance(exc, ValueError):
                message = t(
                    lang,
                    "starting_point_not_found",
                    error=str(exc),
                    place=starting_point.strip(),
                )
            else:
                message = t(lang, "starting_point_unavailable")
            return {
                "trip_requirements": requirements,
                "missing_information": missing,
                "requires_user_input": True,
                "clarification_prompt": message,
                "pending_clarification": {
                    "kind": "details",
                    "fields": ["starting_point"],
                    "question": message,
                },
                "agent_results": {
                    "collector": {
                        "status": "failed",
                        "error": str(exc),
                    }
                },
            }

    missing = _missing_requirements(requirements)
    error_codes = _validate_requirements(requirements)
    # Diagnostics stay in English; only the user-facing text is translated.
    validation_errors = [t("en", f"invalid.{code}") for code in error_codes]
    needs_input = bool(missing or validation_errors)
    responses: list[str] = []
    if error_codes:
        responses.append(
            t(
                lang,
                "correct_details",
                errors=t(lang, "error_sep").join(t(lang, f"invalid.{code}") for code in error_codes),
            )
        )
    if missing:
        responses.append(_clarification_message(missing, lang))
    clarification = " ".join(responses) if responses else None
    result_errors: list[str] = []
    if missing:
        result_errors.append(f"Additional trip information is required: {missing}.")
    if validation_errors:
        result_errors.append(f"Invalid trip information: {validation_errors}.")

    return {
        "trip_requirements": requirements,
        "missing_information": missing,
        "requires_user_input": needs_input,
        "clarification_prompt": clarification,
        "pending_clarification": (
            {
                "kind": "details",
                "fields": missing + [f"invalid:{code}" for code in error_codes],
                "question": clarification,
            }
            if needs_input
            else None
        ),
        "agent_results": {
            "collector": {
                "status": "failed" if needs_input else "success",
                **({"error": " ".join(result_errors)} if needs_input else {}),
            },
        },
    }


__all__ = ["TripRequirements", "create_collector_agent"]
