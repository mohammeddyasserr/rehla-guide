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
from agent.i18n import detect_language, state_language, t
from agent.tools.city_registry import localize_city_name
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
            places.append(
                {
                    "id": str(place_id),
                    "name": str(name),
                    "name_ar": str(place.get("place_name_ar") or ""),
                }
            )
    return places


def plan_place_aliases(state: dict[str, Any]) -> list[dict[str, str]]:
    """Plan places with both the stored English and Arabic names."""
    return _plan_places(state)


def current_plan_place_names(state: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for place in _plan_places(state):
        for name in (place["name"], place.get("name_ar")):
            if name and name not in names:
                names.append(name)
    return names


def _names_match(left: Any, right: Any) -> bool:
    a, b = normalize_name(str(left or "")), normalize_name(str(right or ""))
    return bool(a and b) and (a == b or a in b or b in a)


def _display_place(place: dict[str, Any], lang: str) -> str:
    if lang == "ar" and place.get("name_ar"):
        return str(place["name_ar"])
    return str(place.get("name") or "")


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


def _plan_place_matches(name: str, place: dict[str, str]) -> bool:
    return any(
        _names_match(name, alias)
        for alias in (place.get("name"), place.get("name_ar"))
        if alias
    )


def _match_plan_place(name: str, plan_places: list[dict[str, str]]) -> dict | list | None:
    """Return the single matching plan place, a list of candidates, or None."""
    contained = [place for place in plan_places if _plan_place_matches(name, place)]
    if len(contained) == 1:
        return contained[0]
    if len(contained) > 1:
        return contained
    candidates = []
    for place in plan_places:
        for alias in (place.get("name"), place.get("name_ar")):
            if not alias:
                continue
            match = match_place_name(name, [{"id": place["id"], "name": alias}])
            if match["status"] in {"exact_match", "auto_match"}:
                candidates.append(place)
                break
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        return candidates
    return None


def _same_value(field: str, current: Any, new: Any) -> bool:
    if field == "starting_point" and isinstance(current, dict):
        return isinstance(new, str) and _same_place(current.get("name"), new)
    if isinstance(current, list) and isinstance(new, list):
        return [normalize_name(str(v)) for v in current] == [normalize_name(str(v)) for v in new]
    return current == new


def changed_requirements(
    requirements: dict[str, Any] | None,
    updates: dict[str, Any] | None,
) -> dict[str, Any]:
    """Only the updates that actually change a stored requirement.

    Repeating "3 days" or the same city list is not a change; this lets the
    orchestrator show the current plan instead of asking what to change.
    """
    requirements = requirements or {}
    changed: dict[str, Any] = {}
    for field, value in (updates or {}).items():
        if field in ("cities", "destination_op", "destination_scope"):
            continue
        if not _same_value(field, requirements.get(field), value):
            changed[field] = value
    return changed


_INTEREST_NAMES = {
    "history",
    "museums",
    "archaeology",
    "photography",
    "culture",
    "religion",
    "architecture",
    "nature",
    "food",
    "shopping",
    "beaches",
    "hiking",
    "recreational",
    "relaxation",
}


def _describe(field: str, value: Any, requirements: dict[str, Any], lang: str) -> str:
    # Values (names, dates, amounts, currency codes) are shown as-is. Interest
    # enums are internal English names, so they are localized for the reply.
    if field == "interests" and isinstance(value, list):
        value = t(lang, "list_sep").join(
            t(lang, f"interest.{item}") if str(item) in _INTEREST_NAMES else str(item)
            for item in value
        ) or t(lang, "none")
    elif isinstance(value, list):
        value = t(lang, "list_sep").join(str(item) for item in value) or t(lang, "none")
    if field == "destination" and isinstance(value, str) and lang == "ar":
        value = t(lang, "list_sep").join(
            localize_city_name(part.strip(), lang)
            for part in value.split(",")
            if part.strip()
        )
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

    # "Show me the plan" with no requested change: repeat the current plan
    # rather than asking the user what they want to change.
    language_refresh = False
    if state.get("show_current_plan"):
        plan_text = state.get("last_plan_response") or state.get("response")
        if isinstance(plan_text, str) and plan_text.strip():
            plan_language = detect_language(plan_text)
            if plan_language is None or plan_language == lang:
                return {
                    "revision": None,
                    "requires_user_input": False,
                    "response": plan_text.strip(),
                }
            # The user switched language ("احنا 2 بس" after an English plan).
            # Reusing the stored text would answer in the wrong language, so
            # rebuild the same plan in the new one from the scheduler onwards.
            language_refresh = True
        # No stored text (for example a state restored without one): fall
        # through and let the normal planning path rebuild it.

    # City-slot bookkeeping is not a user-facing change of its own; the
    # destination that it produces is. Keep it for the collector, but do not
    # describe the internal keys.
    internal_slots = {
        key: updates.pop(key)
        for key in ("cities", "destination_op", "destination_scope")
        if key in updates
    }

    changed = {
        field: value
        for field, value in updates.items()
        if not _same_value(field, requirements.get(field), value)
    }
    changes = [_describe(field, value, {**requirements, **changed}, lang) for field, value in changed.items()]
    stages = {_FIELD_STAGE[field] for field in changed if field in _FIELD_STAGE}

    if language_refresh:
        # Nothing changed except the reply language: re-solve and re-render
        # the existing plan in the language of this turn.
        stages.add("scheduler")

    if state.get("force_places_rerun"):
        # "Include all places in X and Y": the city list may be unchanged, but
        # the places stage must run again with the cleared interest filter.
        stages.add("places")
        changes.append(t(lang, "revision_rescope_all"))

    if (
        internal_slots.get("destination_op") == "remove"
        and internal_slots.get("cities")
        and "destination" not in changed
    ):
        stages.add("places")
        removed = t(lang, "list_sep").join(
            localize_city_name(city, lang) for city in internal_slots["cities"]
        )
        changes.append(t(lang, "revision_removed", name=removed))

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
            options = t(lang, "or").join(
                f"'{_display_place(place, lang)}'" for place in match[:3]
            )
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
        changes.append(t(lang, "revision_removed", name=_display_place(match, lang)))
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
        # Repeating an edit that is already applied ("add X" when X is already
        # in the plan) or repeating the same plan request is idempotent: show
        # the current plan again instead of asking the same question forever.
        plan_text = state.get("last_plan_response") or state.get("response")
        if isinstance(plan_text, str) and plan_text.strip():
            return {
                "revision": None,
                "requires_user_input": False,
                "response": "\n\n".join([*notes, plan_text.strip()]).strip(),
            }
        return _ask(" ".join(notes + [t(lang, "revision_what_change")]))

    start = next(stage for stage in STAGE_ORDER if stage in stages)
    rerun = STAGE_ORDER[STAGE_ORDER.index(start):] + ("validation",)
    return {
        "revision": {
            "start": start,
            "snapshot": _snapshot(state),
            "changes": changes + notes,
        },
        "trip_updates": {**changed, **internal_slots},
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
        changes = " ".join(revision.get("changes") or []).strip()
        response = (state.get("response") or "").strip()
        if not changes:
            # A language-only refresh has nothing to announce; the rebuilt
            # plan is the whole answer.
            return {"revision": None, "response": response}
        summary = t(lang, "revision_updated") + " " + changes
        combined = "\n\n".join(part for part in (summary.strip(), response) if part)
        # The chat reply is capped at six lines; a revision preamble must not
        # push a full summary over that limit.
        if len([line for line in combined.splitlines() if line.strip()]) > 6:
            combined = " ".join(
                part for part in (summary.strip(), response) if part
            )
        return {"revision": None, "response": combined}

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
    "changed_requirements",
    "current_plan_place_names",
    "finalize_revision",
    "has_revisable_plan",
    "plan_place_aliases",
    "restore_interrupted_revision",
    "revision_agent",
]
