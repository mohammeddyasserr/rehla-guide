"""Revision node: deterministic handling of changes to an existing trip plan.

The orchestrator only interprets the user's request (requirement updates,
places to add or remove, or a clarification question). This module decides
deterministically which changes are real, which stage is the earliest one
affected, and snapshots the current valid plan so a failed revision can be
rolled back without partially overwriting it.
"""

from __future__ import annotations

import copy
from typing import Any

from agent.agents.collector.agent import _clean_updates, _same_place
from agent.tools.places_tools import match_place_name, normalize_name


# Stages that can be rerun, in workflow order; validation always runs last.
STAGE_ORDER = ("places", "budget", "scheduler")

_FIELD_STAGE = {
    "destination": "places",
    "interests": "places",
    "must_visit_places": "places",
    "budget_amount": "budget",
    "budget_currency": "budget",
    "traveler_count": "budget",
    "children_count": "budget",
    "nationality": "budget",
    "start_date": "scheduler",
    "duration_days": "scheduler",
    "starting_point": "scheduler",
}

_FIELD_LABELS = {
    "destination": "destination",
    "interests": "interests",
    "must_visit_places": "must-visit places",
    "budget_amount": "budget",
    "budget_currency": "budget currency",
    "traveler_count": "number of travelers",
    "children_count": "number of children",
    "nationality": "nationality",
    "start_date": "start date",
    "duration_days": "trip length (days)",
    "starting_point": "starting point",
}

# Everything a revision may overwrite; restored as a whole on failure.
SNAPSHOT_KEYS = (
    "trip_requirements",
    "missing_information",
    "selected_places",
    "budget_summary",
    "pending_budget_decision",
    "trip_plan",
    "plan_valid",
    "validation_errors",
    "retry_budget",
    "retry_scheduler",
    "budget_retries",
    "validation_retries",
    "agent_results",
)


def has_revisable_plan(state: dict[str, Any]) -> bool:
    return bool(state.get("trip_plan")) and state.get("plan_valid") is True


def _plan_places(state: dict[str, Any]) -> list[dict[str, str]]:
    places = []
    for place in (state.get("budget_summary") or {}).get("included_places") or []:
        if not isinstance(place, dict):
            continue
        place_id = place.get("place_id") or place.get("id")
        name = place.get("place_name") or place.get("name")
        if place_id and name:
            places.append({"id": str(place_id), "name": str(name)})
    return places


def current_plan_place_names(state: dict[str, Any]) -> list[str]:
    return [place["name"] for place in _plan_places(state)]


def _names_match(left: Any, right: Any) -> bool:
    a, b = normalize_name(str(left or "")), normalize_name(str(right or ""))
    return bool(a and b) and (a == b or a in b or b in a)


def _match_plan_place(name: str, plan_places: list[dict[str, str]]) -> dict | list | None:
    """Return the single matching plan place, a list of candidates, or None."""
    contained = [place for place in plan_places if _names_match(name, place["name"])]
    if len(contained) == 1:
        return contained[0]
    if len(contained) > 1:
        return contained
    match = match_place_name(name, plan_places)
    if match["status"] in {"exact_match", "auto_match"}:
        return match["place"]
    return match.get("candidates") or None


def _same_value(field: str, current: Any, new: Any) -> bool:
    if field == "starting_point" and isinstance(current, dict):
        return isinstance(new, str) and _same_place(current.get("name"), new)
    if isinstance(current, list) and isinstance(new, list):
        return [normalize_name(str(v)) for v in current] == [normalize_name(str(v)) for v in new]
    return current == new


def _describe(field: str, value: Any, requirements: dict[str, Any]) -> str:
    if isinstance(value, list):
        value = ", ".join(str(item) for item in value) or "none"
    if field == "budget_amount":
        currency = requirements.get("budget_currency")
        value = f"{value} {currency}" if currency else value
    return f"Changed {_FIELD_LABELS.get(field, field)} to {value}."


def _ask(question: str) -> dict[str, Any]:
    """Ask for clarification and change nothing."""
    return {"revision": None, "clarification_prompt": question, "requires_user_input": True}


def _snapshot(state: dict[str, Any]) -> dict[str, Any]:
    return {key: copy.deepcopy(state.get(key)) for key in SNAPSHOT_KEYS}


def revision_agent(state: dict[str, Any]) -> dict[str, Any]:
    if state.get("clarification_prompt"):
        # The orchestrator already found the request ambiguous or unsupported.
        return {"revision": None, "requires_user_input": True}

    requirements = dict(state.get("trip_requirements") or {})
    raw_updates = state.get("trip_updates") or {}
    updates = _clean_updates(raw_updates)
    if raw_updates.get("start_date") and "start_date" not in updates:
        return _ask("Which exact start date (YYYY-MM-DD) should I move your trip to?")

    changed = {
        field: value
        for field, value in updates.items()
        if not _same_value(field, requirements.get(field), value)
    }
    changes = [_describe(field, value, {**requirements, **changed}) for field, value in changed.items()]
    stages = {_FIELD_STAGE[field] for field in changed if field in _FIELD_STAGE}

    edits = state.get("itinerary_edits") or {}
    plan_places = _plan_places(state)
    must_visit = list(changed.get("must_visit_places", requirements.get("must_visit_places")) or [])
    excluded_ids = list(requirements.get("excluded_place_ids") or [])
    places_edited = False
    notes: list[str] = []

    for name in edits.get("remove_places") or []:
        match = _match_plan_place(name, plan_places)
        if match is None:
            return _ask(f"I couldn't find '{name}' in your current plan. Which place should I remove?")
        if isinstance(match, list):
            options = " or ".join(f"'{place['name']}'" for place in match[:3])
            return _ask(f"Which place should I remove: {options}?")
        if match["id"] not in excluded_ids:
            excluded_ids.append(match["id"])
        must_visit = [item for item in must_visit if not _names_match(item, match["name"])]
        changes.append(f"Removed {match['name']}.")
        places_edited = True

    for name in edits.get("add_places") or []:
        if any(_names_match(name, place["name"]) for place in plan_places):
            notes.append(f"{name} is already in your plan.")
            continue
        if not any(_names_match(name, item) for item in must_visit):
            must_visit.append(name)
        changes.append(f"Added {name}.")
        places_edited = True

    if places_edited:
        stages.add("places")
        changed["must_visit_places"] = must_visit

    if not stages:
        return _ask(" ".join(notes + ["What would you like to change in your plan?"]))

    start = next(stage for stage in STAGE_ORDER if stage in stages)
    rerun = STAGE_ORDER[STAGE_ORDER.index(start):] + ("validation",)
    return {
        "revision": {
            "start": start,
            "snapshot": _snapshot(state),
            "changes": changes + notes,
        },
        "trip_updates": changed,
        "trip_requirements": {**requirements, "excluded_place_ids": excluded_ids}
        if excluded_ids
        else requirements,
        "plan_valid": False,
        "validation_errors": [],
        "retry_budget": False,
        "retry_scheduler": False,
        "budget_retries": 0,
        "validation_retries": 0,
        # Mark rerun stages so stale successes can't count for this revision.
        "agent_results": {stage: {"status": "pending"} for stage in rerun},
    }


def finalize_revision(state: dict[str, Any]) -> dict[str, Any]:
    """Keep a validated revision, or restore the previous plan unchanged."""
    revision = state.get("revision")
    if not revision:
        return {}

    validation = (state.get("agent_results") or {}).get("validation") or {}
    if state.get("plan_valid") is True and validation.get("status") == "success":
        summary = "I updated your plan. " + " ".join(revision.get("changes") or [])
        parts = [summary.strip(), (state.get("response") or "").strip()]
        return {"revision": None, "response": "\n\n".join(part for part in parts if part)}

    reason = (
        state.get("clarification_prompt")
        or state.get("response")
        or "Something went wrong while updating the plan."
    )
    return {
        **copy.deepcopy(revision.get("snapshot") or {}),
        "revision": None,
        "clarification_prompt": None,
        "requires_user_input": True,
        "response": (
            f"I couldn't apply that change. {reason.strip()}\n\n"
            "Your current plan has not been changed."
        ),
    }


def restore_interrupted_revision(state: dict[str, Any]) -> dict[str, Any]:
    """Roll back a revision that a crash left unfinished on a previous turn."""
    revision = state.get("revision")
    if not revision:
        return {}
    return {**copy.deepcopy(revision.get("snapshot") or {}), "revision": None}


__all__ = [
    "current_plan_place_names",
    "finalize_revision",
    "has_revisable_plan",
    "restore_interrupted_revision",
    "revision_agent",
]
