from unittest.mock import patch

from agent.agents.places.agent import places_agent
from agent.tools.places_tools import match_place_name


PLACES = [
    {"id": "1", "name": "Egyptian Museum"},
    {"id": "2", "name": "Grand Egyptian Museum"},
    {"id": "3", "name": "Cairo Tower"},
]


def test_match_place_name_exact_match():
    result = match_place_name(" egyptian   museum ", PLACES)

    assert result == {"status": "exact_match", "place": PLACES[0]}


def test_match_place_name_auto_matches_typo():
    result = match_place_name("Egyptain Museum", PLACES)

    assert result["status"] == "auto_match"
    assert result["place"]["id"] == "1"
    assert result["place"]["similarity"] >= 92


def test_match_place_name_returns_candidates_for_ambiguous_request():
    result = match_place_name("Egyptian", PLACES)

    assert result["status"] == "requires_user_input"
    assert result["candidates"]


def test_places_agent_includes_candidates_in_clarification_request():
    ambiguous_match = {
        "status": "requires_user_input",
        "candidates": PLACES[:2],
    }

    with (
        patch("agent.agents.places.agent.get_places", return_value=PLACES),
        patch(
            "agent.agents.places.agent.match_place_name",
            return_value=ambiguous_match,
        ),
    ):
        result = places_agent({
            "trip_requirements": {
                "destination": "Cairo",
                "must_visit_places": ["Egyptian"],
            },
        })

    assert result["agent_results"]["places"]["clarification_requests"] == [
        {
            "requested_name": "Egyptian",
            "options": [
                {"id": "1", "name": "Egyptian Museum", "name_ar": None},
                {"id": "2", "name": "Grand Egyptian Museum", "name_ar": None},
            ],
        },
    ]
    assert result["trip_requirements"]["must_visit_places"] == []
    assert result["response"] == (
        "What do you mean by 'Egyptian'? Did you mean "
        "'Egyptian Museum', or 'Grand Egyptian Museum'?"
    )


def test_places_agent_does_not_reseed_the_previous_selection():
    # Everything is rebuilt from the current requirements: an old must-visit
    # priority is not reused, and a city with places never yields an empty,
    # "no places" result just because the interest filter matched nothing.
    with (
        patch("agent.agents.places.agent.get_places", return_value=PLACES),
        patch("agent.agents.places.agent.search_places", return_value=[]),
    ):
        result = places_agent({
            "trip_requirements": {
                "destination": "Cairo",
                "must_visit_places": ["Cairo Tower"],
                "interests": ["history"],
            },
            "selected_places": [
                {"id": "1", "priority": "must_visit"},
                {"id": "3", "priority": "must_visit"},
            ],
        })

    priorities = {place["id"]: place["priority"] for place in result["selected_places"]}
    assert priorities["3"] == "must_visit"
    # The stale must-visit on place 1 is not reused.
    assert priorities.get("1") != "must_visit"
    assert result["requires_user_input"] is False


def test_places_agent_never_readds_an_excluded_place():
    with (
        patch("agent.agents.places.agent.get_places", return_value=PLACES),
        patch("agent.agents.places.agent.search_places", return_value=[]),
    ):
        result = places_agent({
            "trip_requirements": {
                "destination": "Cairo",
                "must_visit_places": ["Cairo Tower"],
                "interests": ["history"],
                "excluded_place_ids": ["1"],
            },
        })

    ids = {place["id"] for place in result["selected_places"]}
    assert "1" not in ids
    assert "3" in ids


def test_places_agent_asks_for_a_corrected_name_when_there_are_no_candidates():
    with (
        patch("agent.agents.places.agent.get_places", return_value=[]),
        patch(
            "agent.agents.places.agent.match_place_name",
            return_value={"status": "no_match", "candidates": []},
        ),
    ):
        result = places_agent({
            "trip_requirements": {
                "destination": "Cairo",
                "must_visit_places": ["Atlantis Museum"],
            },
        })

    assert result["response"] == (
        "I couldn't find a place matching 'Atlantis Museum'. "
        "Could you clarify the place name?"
    )