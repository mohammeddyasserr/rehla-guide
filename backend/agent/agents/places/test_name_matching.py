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
                {"id": "1", "name": "Egyptian Museum"},
                {"id": "2", "name": "Grand Egyptian Museum"},
            ],
        },
    ]
    assert result["trip_requirements"]["must_visit_places"] == []
    assert result["response"] == (
        "What do you mean by 'Egyptian'? Did you mean "
        "'Egyptian Museum', or 'Grand Egyptian Museum'?"
    )


def test_places_agent_drops_places_the_user_removed():
    with patch("agent.agents.places.agent.get_places", return_value=PLACES):
        result = places_agent({
            "trip_requirements": {
                "destination": "Cairo",
                "must_visit_places": ["Cairo Tower"],
                "interests": [],
            },
            "selected_places": [
                {"id": "1", "priority": "must_visit"},
                {"id": "3", "priority": "must_visit"},
            ],
        })

    assert result["selected_places"] == [
        {"id": "3", "priority": "must_visit"},
    ]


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