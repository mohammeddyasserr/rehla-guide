from typing import Any

from agent.i18n import join_choices, state_language, t
from agent.tools.places_tools import (
    get_places,
    match_place_name,
    search_places,
)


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


def _clarification_response(
    clarification_requests: list[dict[str, Any]],
    lang: str = "en",
) -> str:
    questions = []

    for request in clarification_requests:
        requested_name = request["requested_name"]
        candidate_names = [
            place["name"] for place in request["options"]
        ]

        if candidate_names:
            questions.append(
                t(
                    lang,
                    "place_did_you_mean",
                    name=requested_name,
                    options=join_choices(lang, candidate_names),
                )
            )
        else:
            questions.append(t(lang, "place_not_found", name=requested_name))

    return "\n".join(questions)


def places_agent(state: dict[str, Any]) -> dict[str, Any]:
    """Find requested and recommended places using trip requirements."""

    lang = state_language(state)
    requirements = state.get("trip_requirements") or {}

    city = requirements.get("destination")
    must_visit_places = requirements.get("must_visit_places") or []
    interests = requirements.get("interests") or []
    excluded_ids = {str(place_id) for place_id in requirements.get("excluded_place_ids") or []}

    # Rebuild the selection from the current requirements on every entry.
    # Seeding from the previous selection kept places the user had removed
    # (for example after answering a budget question), so it is intentionally
    # not reused here. Duplicates are still prevented by ``selected_ids``.
    selected_places: list[dict[str, Any]] = []
    selected_ids: set[str] = set()

    def add_place(place: dict[str, Any], priority: str) -> None:
        place_id = str(place["id"])
        if place_id in selected_ids:
            if priority == "must_visit":
                for item in selected_places:
                    if item["id"] == place_id:
                        item["priority"] = "must_visit"
                        break
            return
        selected_places.append({"id": place_id, "priority": priority})
        selected_ids.add(place_id)

    clarification_requests = []
    unresolved_names = set()
    city_places = get_places(city=city) if must_visit_places else []

    # 1. Find places explicitly requested by the user.
    for requested_name in must_visit_places:
        match = match_place_name(
            requested_name,
            city_places,
        )

        if match["status"] in {"exact_match", "auto_match"}:
            add_place(match["place"], "must_visit")

        else:
            unresolved_names.add(requested_name)
            clarification_requests.append({
                "requested_name": requested_name,
                "options": [
                    {
                        "id": place["id"],
                        "name": place["name"],
                    }
                    for place in match["candidates"]
                ],
            })

    # 2. Stop if any requested place needs clarification.
    if clarification_requests:
        updated_requirements = {
            **requirements,
            "must_visit_places": [
                name for name in must_visit_places
                if name not in unresolved_names
            ],
        }
        question = _clarification_response(clarification_requests, lang)
        return {
            "trip_requirements": updated_requirements,
            "selected_places": selected_places,
            "requires_user_input": True,
            "response": question,
            # Lets the orchestrator read a short reply as the chosen option.
            "pending_clarification": {
                "kind": "choice",
                "target": "must_visit_places",
                "question": question,
                "requests": [
                    {
                        "requested_name": request["requested_name"],
                        "options": [option["name"] for option in request["options"]],
                    }
                    for request in clarification_requests
                ],
            },
            "agent_results": {
                "places": {
                    "status": "failed",
                    "error": "Some requested places require clarification.",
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
            # Places the user removed from a plan are not re-added as optional.
            if str(place["id"]) in excluded_ids:
                continue
            add_place(place, "optional")

    # 3b. Ask for input when nothing matched instead of passing an empty list on.
    if not selected_places:
        interest_text = (
            t(lang, "list_sep").join(str(interest) for interest in interests)
            if interests
            else t(lang, "your_interests")
        )
        return {
            "selected_places": [],
            "requires_user_input": True,
            "response": t(
                lang,
                "no_places_for_interests",
                city=city or t(lang, "your_destination"),
                interests=interest_text,
            ),
            "agent_results": {
                "places": {
                    "status": "failed",
                    "error": "No places matched the destination and interests.",
                },
            },
        }

    # 4. Return selected place IDs and priorities.
    return {
        "selected_places": selected_places,
        "requires_user_input": False,
        "response": None ,
        "agent_results": {
            "places": {
                "status": "success",
                "total_places": len(selected_places),
            },
        },
    }

