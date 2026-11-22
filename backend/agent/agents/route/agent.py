"""Route Agent: collect a start point and order selected places."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from agent.tools.maps_tools import order_places_by_road_distance


def _latest_user_text(messages: list[Any]) -> str:
    for message in reversed(messages):
        if isinstance(message, dict):
            role = message.get("role") or message.get("type")
            content = message.get("content", "")
        else:
            role = getattr(message, "type", None) or getattr(message, "role", None)
            content = getattr(message, "content", "")
        if role in ("user", "human") and isinstance(content, str):
            return content.strip()
    return ""


def _matches_place(value: Any, places: list[dict[str, Any]]) -> dict[str, Any] | None:
    if isinstance(value, dict):
        value_id = value.get("id")
        value_name = value.get("name") or value.get("label")
        if value.get("latitude") is not None and value.get("longitude") is not None:
            return value
    else:
        value_id = None
        value_name = value.strip() if isinstance(value, str) else None

    for place in places:
        if value_id is not None and str(place.get("id")) == str(value_id):
            return place
        for field in ("name", "address"):
            candidate = place.get(field)
            if value_name and candidate and value_name.casefold() == candidate.casefold():
                return place
    return None


def _resolve_starting_point(
    value: Any, selected_places: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Resolve requirement value from coordinates or saved Supabase places."""
    match = _matches_place(value, selected_places)
    if match is not None:
        return match

    if isinstance(value, dict):
        place_id = value.get("id")
        search_text = value.get("name") or value.get("address") or value.get("label")
    else:
        place_id = value if isinstance(value, str) else None
        search_text = value if isinstance(value, str) else None

    # Import database-backed helpers only when the starting point needs lookup.
    from agent.tools.places_tools import get_place_by_id, search_places

    if place_id:
        try:
            normalized_id = str(UUID(str(place_id)))
        except (TypeError, ValueError, AttributeError):
            normalized_id = None
        if normalized_id:
            saved_place = get_place_by_id(normalized_id)
            if saved_place:
                return saved_place

    if search_text:
        try:
            matches = search_places(name=str(search_text), limit=10)
        except ValueError:
            matches = []
        normalized = str(search_text).strip().casefold()
        for place in matches:
            if normalized in {
                str(place.get("name") or "").strip().casefold(),
                str(place.get("address") or "").strip().casefold(),
            }:
                return place
    return None


def _route_agent(state: dict[str, Any]) -> dict[str, Any]:
    selected_places = state.get("selected_places") or []
    if not selected_places:
        return {
            "requires_user_input": True,
            "response": "I need the selected places before I can build the route.",
            "agent_results": {
                **(state.get("agent_results") or {}),
                "route": {"status": "needs_places"},
            },
        }

    requirements = state.get("trip_requirements") or {}
    requested_start = (
        state.get("starting_point")
        or requirements.get("starting_point")
        or _latest_user_text(state.get("messages", []))
    )
    starting_point = _resolve_starting_point(requested_start, selected_places)

    if starting_point is None:
        available_places = ", ".join(
            str(place.get("name") or place.get("id"))
            for place in selected_places
        )
        response = (
            "I couldn't resolve your starting point from the trip requirements. "
            "Please choose a saved place or provide its coordinates (latitude and longitude). "
            f"Selected places: {available_places}."
        )
        return {
            "requires_user_input": True,
            "starting_point": requested_start if isinstance(requested_start, dict) else None,
            "response": response,
            "agent_results": {
                **(state.get("agent_results") or {}),
                "route": {"status": "needs_starting_point"},
            },
        }

    # If the user starts at one of the selected destinations, treat it as the
    # origin instead of visiting it a second time as a destination.
    destinations = [
        place for place in selected_places
        if starting_point.get("id") is None
        or str(place.get("id")) != str(starting_point.get("id"))
    ]
    if not destinations:
        return {
            "requires_user_input": True,
            "response": "Please select at least one destination after your starting point.",
            "agent_results": {
                **(state.get("agent_results") or {}),
                "route": {"status": "needs_destinations"},
            },
        }

    try:
        route = order_places_by_road_distance(destinations, starting_point)
    except (ValueError, RuntimeError) as exc:
        return {
            "requires_user_input": False,
            "errors": [
                *(state.get("errors") or []),
                {"agent": "route", "message": str(exc)},
            ],
            "response": f"I couldn't build the route: {exc}",
            "agent_results": {
                **(state.get("agent_results") or {}),
                "route": {"status": "error", "message": str(exc)},
            },
        }

    return {
        "starting_point": starting_point,
        "route": route,
        "requires_user_input": False,
        "response": "The route is ready, ordered by total road distance from your starting point.",
        "agent_results": {
            **(state.get("agent_results") or {}),
            "route": {
                "status": "ready",
                "ordered_place_ids": route["ordered_place_ids"],
                "total_distance_meters": route["total_distance_meters"],
            },
        },
    }


def create_route_agent():
    """Create a route node compatible with the project's state-based agents."""
    return _route_agent


__all__ = ["create_route_agent"]
