from typing import Any
from agent.tools.places_tools import search_places


PLACES_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "search_places",
            "description": (
                "Search for tourist places in a specific city "
                "by place name or category."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "The destination city.",
                    },
                    "name": {
                        "type": "string",
                        "description": (
                            "The specific place name to search for. "
                            "Use this for must-visit places."
                        ),
                    },
                    "category": {
                        "type": "string",
                        "description": (
                            "The place category to search for. "
                            "Use this to find optional places based on interests."
                        ),
                    },
                },
                "required": ["city"],
            },
        },
    }
]



def _normalize_name(name: str) -> str:
    """Normalize names before comparing them."""
    return " ".join(name.strip().lower().split())


def places_agent(state: dict[str, Any]) -> dict[str, Any]:
    """Find requested and recommended places using trip requirements."""

    requirements = state.get("trip_requirements") or {}

    city = requirements.get("destination")
    must_visit_places = requirements.get("must_visit_places") or []
    interests = requirements.get("interests") or []

    if not city:
        return {
            "agent_results": {
                **(state.get("agent_results") or {}),
                "places": {
                    "status": "failed",
                    "response": "Please specify the destination city first.",
                },
            }
        }

    selected_places = state.get("selected_places") or []
    clarification_requests = []
    selected_ids = set()

    # 1. Find places explicitly requested by the user.
    for requested_name in must_visit_places:

        results = search_places(
            city=city,
            name=requested_name,
        )

        exact_matches = [
            place
            for place in results
            if _normalize_name(place["name"])
            == _normalize_name(requested_name)
        ]

        if len(exact_matches) == 1:
            place = exact_matches[0]

            if place["id"] not in selected_ids:
                selected_places.append({
                    "id": place["id"],
                    "priority": "must_visit",
                })
                selected_ids.add(place["id"])

        else:
            clarification_requests.append({
                "requested_name": requested_name,
                "options": [
                    {
                        "id": place["id"],
                        "name": place["name"],
                    }
                    for place in results
                ],
            })

    # 2. Stop if any requested place needs clarification.
    if clarification_requests:
        return {
            "selected_places": selected_places,
            "agent_results": {
                **(state.get("agent_results") or {}),
                "places": {
                    "status": "failed",
                    "clarification_requests": clarification_requests,
                },
            },
        }

    # 3. Find optional places based on user interests.
    for interest in interests:

        results = search_places(
            city=city,
            category=interest,
        )

        for place in results:
            if place["id"] not in selected_ids:
                selected_places.append({
                    "id": place["id"],
                    "priority": "optional",
                })
                selected_ids.add(place["id"])

    # 4. Return selected place IDs and priorities.
    return {
        "selected_places": selected_places,
        "agent_results": {
            **(state.get("agent_results") or {}),
            "places": {
                "status": "success",
                "total_places": len(selected_places),
            },
        },
    }

