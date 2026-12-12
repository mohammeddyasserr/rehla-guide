"""Collector Agent: collect and merge trip requirements."""

from __future__ import annotations

import logging
import math
import re
from datetime import date, timedelta
from typing import Any

from agent.i18n import state_language, t
from agent.tools.maps_tools import geocode_location
from agent.tools.city_registry import localize_city_name, resolve_city
from agent.agents.collector.extraction import is_country_destination, primary_city
from agent.agents.collector.city_slots import CITY_SLOT_KEYS, city_list, merge_city_slots

from pydantic import BaseModel


logger = logging.getLogger(__name__)


def _duration_text(lang: str, days: int) -> str:
    # "2 أيام" is not idiomatic Arabic; use the dual form.
    if lang == "ar":
        if days == 1:
            return "يوم واحد"
        if days == 2:
            return "يومين"
    return t(lang, "known.duration", days=days)


def _travelers_text(lang: str, count: int) -> str:
    # "1 مسافرين" (1 travellers) was wrong for singular and dual counts.
    if lang == "ar":
        if count == 1:
            return "مسافر واحد"
        if count == 2:
            return "مسافران"
        if 3 <= count <= 10:
            return f"{count} مسافرين"
        return f"{count} مسافرًا"
    return t(lang, "known.travelers", count=count)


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
    known = set(TripRequirements.model_fields) | set(CITY_SLOT_KEYS)
    updates = {
        key: value
        for key, value in trip_updates.items()
        if key in known and value is not None
    }
    if "start_date" in updates:
        if _is_exact_iso_date(updates["start_date"]):
            updates["start_date"] = updates["start_date"].strip()
            if date.fromisoformat(updates["start_date"]) < date.today():
                # A past start date cannot be scheduled. Dropping it keeps the
                # field open instead of building a plan in the past (the model
                # sometimes resolved "12 December" to an old year).
                logger.info(
                    "Dropping past start_date update: %r", updates["start_date"]
                )
                updates.pop("start_date")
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


def _starting_point_was_defaulted(
    requirements: dict[str, Any],
    previous_cities: list[str],
    previous_start: Any,
) -> bool:
    """True when the stored starting point was derived, not typed by the user.

    A new plan should start in its own first city. Only an explicitly stated
    starting point ("I arrive in Aswan") survives replacing the destination;
    an auto-derived one (the old plan's first city) must be recomputed.
    Older states have no explicit flag, so a starting point whose name is one
    of the previous destination cities is treated as derived.
    """
    if requirements.get("starting_point_assumed"):
        return True
    name = (
        previous_start.get("name")
        if isinstance(previous_start, dict)
        else previous_start
    )
    if not isinstance(name, str) or not name.strip():
        return False
    normalized = _normalized_text(name)
    for city in previous_cities:
        city_normalized = _normalized_text(city)
        if city_normalized and (
            normalized == city_normalized
            or normalized.startswith(city_normalized + ",")
        ):
            return True
    return False


# Only these three details are required before planning (G4). Everything else
# has a safe default: start date = tomorrow, children = 0, nationality =
# foreign tourist (stated in the plan), budget = optional, interests = all,
# starting point = the first destination city.
_REQUIRED_FIELDS = ("destination", "duration_days", "traveler_count")


def _missing_requirements(requirements: dict[str, Any]) -> list[str]:
    """Deterministically identify the few details needed before planning."""
    missing: list[str] = []
    if not requirements.get("destination"):
        missing.append("destination")
    duration = requirements.get("duration_days")
    if duration is None or duration == "" or (isinstance(duration, int) and duration < 1):
        missing.append("duration_days")
    travelers = requirements.get("traveler_count")
    if travelers is None or travelers == "":
        missing.append("traveler_count")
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


def _localized_place(name: str, lang: str) -> str:
    """Show canonical English city names in Arabic for Arabic replies."""
    if lang == "ar":
        parts = [part.strip() for part in name.split(",") if part.strip()]
        if parts:
            return t(lang, "list_sep").join(
                localize_city_name(part, lang) for part in parts
            )
        return localize_city_name(name, lang)
    return name


def _known_summary(requirements: dict[str, Any], lang: str) -> str:
    """A short recap of what the collector already understands.

    Repeating a wall of questions after the user has already answered some of
    them felt like the app was ignoring them. The recap shows the known
    details and asks only about the rest.
    """
    parts: list[str] = []
    destination = requirements.get("destination")
    if isinstance(destination, str) and destination.strip():
        parts.append(
            t(
                lang,
                "known.destination",
                place=_localized_place(destination.strip(), lang),
            )
        )
    duration = requirements.get("duration_days")
    if duration:
        parts.append(_duration_text(lang, duration))
    start_date = requirements.get("start_date")
    if (
        isinstance(start_date, str)
        and start_date.strip()
        and not requirements.get("start_date_assumed")
    ):
        parts.append(t(lang, "known.start_date", date=start_date.strip()))
    travelers = requirements.get("traveler_count")
    if travelers:
        parts.append(_travelers_text(lang, travelers))
    budget = requirements.get("budget_amount")
    currency = requirements.get("budget_currency")
    if budget is not None and currency:
        if isinstance(budget, float) and budget.is_integer():
            budget = int(budget)
        parts.append(
            t(lang, "known.budget", amount=budget, currency=currency)
        )
    return t(lang, "list_sep").join(parts)


def _clarification_message(
    missing: list[str],
    lang: str = "en",
    requirements: dict[str, Any] | None = None,
) -> str:
    """Ask only the missing required details, in one short message.

    Required details are the destination, the duration, and the number of
    travellers. Start date, nationality, budget, interests, and starting point
    have safe defaults and are never turned into blocking questions.
    """
    groups: list[str] = []
    if "destination" in missing:
        groups.append(t(lang, "ask.destination"))
    if "duration_days" in missing:
        groups.append(t(lang, "ask.duration_days"))
    if "traveler_count" in missing:
        groups.append(t(lang, "ask.traveler_count"))

    body = "\n".join(f"• {group}" for group in groups)
    message = f"{t(lang, 'ask.intro')}\n{body}"
    summary = _known_summary(requirements or {}, lang)
    if summary:
        message = f"{t(lang, 'ask.ack', summary=summary)}\n{message}"
    return message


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
    previous_cities = city_list(requirements)
    explicit_start = "starting_point" in updated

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
        **merge_city_slots(requirements, updated),
    }

    # Starting a new plan ("start a new plan", an explicit replace, or a
    # country-wide request) must not keep the previous plan's auto-derived
    # starting point. Otherwise a new Cairo plan after a Luxor plan starts the
    # day in Luxor, every Cairo visit is unreachable and gets dropped.
    destination_replaced = (
        updated.get("destination_op") in ("replace", "remove")
        or updated.get("destination_scope") == "country"
    )
    if (
        destination_replaced
        and "starting_point" not in updated
        and _starting_point_was_defaulted(
            requirements, previous_cities, previous_start
        )
    ):
        requirements.pop("starting_point", None)
        requirements.pop("starting_point_assumed", None)

    # Children are optional: default to zero so the collector never loops on
    # "How many children?".
    if requirements.get("children_count") is None:
        requirements["children_count"] = 0

    # G4 defaults. They keep the assistant from asking optional questions:
    # the trip starts tomorrow, prices assume a foreign tourist until the
    # traveller says otherwise, and "no preference" means every category.
    if "start_date" in updated:
        requirements.pop("start_date_assumed", None)
    elif not requirements.get("start_date"):
        requirements["start_date"] = (
            date.today() + timedelta(days=1)
        ).isoformat()
        requirements["start_date_assumed"] = True

    if "nationality" in updated:
        requirements.pop("nationality_assumed", None)
    elif not requirements.get("nationality"):
        requirements["nationality"] = "foreigner"
        requirements["nationality_assumed"] = True

    if requirements.get("interests") is None:
        requirements["interests"] = []

    # A trip normally starts in the destination city unless the traveller says
    # otherwise. Without this default, a request like "a 3-day Luxor itinerary"
    # still asked "Where would you like to start your trip from?".
    # A multi-city destination ("Luxor, Aswan") starts in its first city; the
    # whole list is not a geocodable place name. A country-wide trip starts in
    # Cairo, which is the practical entry point and a real geocodable base.
    if not requirements.get("starting_point") and requirements.get("destination"):
        destination_value = requirements["destination"]
        if is_country_destination(destination_value):
            requirements["starting_point"] = "Cairo"
        else:
            requirements["starting_point"] = (
                primary_city(destination_value) or destination_value
            )
        requirements["starting_point_assumed"] = True

    starting_point = requirements.get("starting_point")
    if explicit_start:
        requirements.pop("starting_point_assumed", None)
    if isinstance(starting_point, str) and starting_point.strip():
        if is_country_destination(starting_point):
            # The country is not a hotel base. Cairo is the default entry point.
            requirements["starting_point"] = "Cairo"
            starting_point = "Cairo"
        destination_value = requirements.get("destination")
        primary_destination = (
            "Cairo"
            if is_country_destination(destination_value)
            else primary_city(destination_value)
        )
        try:
            resolved = geocode_location(
                starting_point.strip(),
                context=primary_destination,
            )
            requirements["starting_point"] = resolved
        except (ValueError, RuntimeError) as exc:
            if explicit_start:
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

            # The starting point is optional. If the default city cannot be
            # geocoded, use the registry's stored coordinates, or simply skip
            # it rather than blocking a plan the user already described.
            record = resolve_city(starting_point.strip())
            if (
                record is not None
                and record.latitude is not None
                and record.longitude is not None
            ):
                requirements["starting_point"] = {
                    "name": record.name,
                    "latitude": record.latitude,
                    "longitude": record.longitude,
                }
            else:
                logger.info(
                    "Skipping default starting point %r after geocode failure: %s",
                    starting_point,
                    exc,
                )
                requirements.pop("starting_point", None)
                requirements.pop("starting_point_assumed", None)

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
        responses.append(_clarification_message(missing, lang, requirements))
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
