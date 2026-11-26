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
from agent.i18n import state_language, t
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


def match_option(
    answer: str,
    options: list[str],
    fragment_only: bool = False,
) -> str | list[str] | None:
    """Match a reply to one of the offered option names.

    Returns the chosen name, the still-ambiguous names, or None. A bare
    number picks that option. With `fragment_only` the reply must itself be
    part of an option name (or an exact name), so a whole question that merely
    mentions an option ("history of the Coptic Museum?") is not an answer.
    """
    text = normalize_name(str(answer or "")).strip(" .!?,;:'\"")
    if not text or not options:
        return None
    if text.isdigit():
        index = int(text) - 1
        return options[index] if 0 <= index < len(options) else None
    if len(text) < 3:
        return None
    exact = [name for name in options if normalize_name(name) == text]
    if fragment_only:
        hits = exact or [name for name in options if text in normalize_name(name)]
    else:
        hits = exact or [name for name in options if _names_match(text, name)]
        if not hits:
            match = match_place_name(text, [{"id": name, "name": name} for name in options])
            if match["status"] in {"exact_match", "auto_match"}:
                return match["place"]["name"]
    if len(hits) == 1:
        return hits[0]
    return hits or None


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


def _describe(field: str, value: Any, requirements: dict[str, Any], lang: str) -> str:
    # Values (names, dates, amounts, currency codes) are shown as-is.
    if isinstance(value, list):
        value = t(lang, "list_sep").join(str(item) for item in value) or t(lang, "none")
    if field == "budget_amount":
        currency = requirements.get("budget_currency")
        value = f"{value} {currency}" if currency else value
    return t(lang, "revision_changed", field=t(lang, f"field.{field}"), value=value)


def _ask(question: str, pending: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ask for clarification and change nothing; remember what was asked."""
    return {
        "revision": None,
        "clarification_prompt": question,
        "requires_user_input": True,
        "pending_clarification": pending or {"kind": "details", "question": question},
    }


def _snapshot(state: dict[str, Any]) -> dict[str, Any]:
    return {key: copy.deepcopy(state.get(key)) for key in SNAPSHOT_KEYS}


def revision_agent(state: dict[str, Any]) -> dict[str, Any]:
    if state.get("clarification_prompt"):
        # The orchestrator already found the request ambiguous or unsupported.
        return {
            "revision": None,
            "requires_user_input": True,
            "pending_clarification": {"kind": "details", "question": state["clarification_prompt"]},
        }

    lang = state_language(state)
    requirements = dict(state.get("trip_requirements") or {})
    raw_updates = state.get("trip_updates") or {}
    updates = _clean_updates(raw_updates)
    if raw_updates.get("start_date") and "start_date" not in updates:
        return _ask(t(lang, "revision_exact_date"))

    changed = {
        field: value
        for field, value in updates.items()
        if not _same_value(field, requirements.get(field), value)
    }
    changes = [_describe(field, value, {**requirements, **changed}, lang) for field, value in changed.items()]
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
            return _ask(t(lang, "revision_place_not_found", name=name))
        if isinstance(match, list):
            options = t(lang, "or").join(f"'{place['name']}'" for place in match[:3])
            question = t(lang, "revision_which_remove", options=options)
            return _ask(
                question,
                {
                    "kind": "choice",
                    "target": "remove_places",
                    "question": question,
                    "requests": [
                        {"requested_name": name, "options": [place["name"] for place in match[:3]]}
                    ],
                },
            )
        if match["id"] not in excluded_ids:
            excluded_ids.append(match["id"])
        must_visit = [item for item in must_visit if not _names_match(item, match["name"])]
        changes.append(t(lang, "revision_removed", name=match["name"]))
        places_edited = True

    for name in edits.get("add_places") or []:
        if any(_names_match(name, place["name"]) for place in plan_places):
            notes.append(t(lang, "revision_already_in_plan", name=name))
            continue
        if not any(_names_match(name, item) for item in must_visit):
            must_visit.append(name)
        changes.append(t(lang, "revision_added", name=name))
        places_edited = True

    if places_edited:
        stages.add("places")
        changed["must_visit_places"] = must_visit

    if not stages:
        return _ask(" ".join(notes + [t(lang, "revision_what_change")]))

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

    lang = state_language(state)
    validation = (state.get("agent_results") or {}).get("validation") or {}
    if state.get("plan_valid") is True and validation.get("status") == "success":
        summary = t(lang, "revision_updated") + " " + " ".join(revision.get("changes") or [])
        parts = [summary.strip(), (state.get("response") or "").strip()]
        return {"revision": None, "response": "\n\n".join(part for part in parts if part)}

    reason = (
        state.get("clarification_prompt")
        or state.get("response")
        or t(lang, "revision_error")
    )
    return {
        **copy.deepcopy(revision.get("snapshot") or {}),
        "revision": None,
        "clarification_prompt": None,
        "requires_user_input": True,
        "response": t(lang, "revision_failed", reason=reason.strip()),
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
