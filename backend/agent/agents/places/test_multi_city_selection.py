"""Multi-city selection: every named city must reach the itinerary."""

import os
import sys
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.places import agent as places_module  # noqa: E402


def _place(index, name, city, category, latitude, longitude):
    return {
        "id": f"p{index}",
        "name": name,
        "name_ar": name,
        "city": city,
        "category": {"main": "historical", "subcategories": [category]},
        "latitude": latitude,
        "longitude": longitude,
        "ticket_price": {},
        "opening_hours": {},
        "average_visit": 60,
        "price_status": "known",
        "hours_status": "derived",
    }


PLACES = [
    _place(1, "Karnak", "Luxor", "history", 25.7188, 32.6573),
    _place(2, "Luxor Temple", "Luxor", "history", 25.6995, 32.6391),
    _place(3, "Valley of the Kings", "Luxor", "history", 25.7402, 32.6014),
    _place(4, "Philae", "Aswan", "history", 24.0258, 32.8844),
    _place(5, "High Dam", "Aswan", "history", 23.9706, 32.8775),
    _place(6, "Nubian Villages", "Aswan", "culture", 24.0911, 32.8892),
]


def _run(destination, duration_days, places=PLACES):
    state = {
        "response_language": "en",
        "trip_requirements": {
            "destination": destination,
            "duration_days": duration_days,
            "traveler_count": 2,
            "interests": [],
        },
    }
    with patch.object(places_module, "get_places", lambda city=None: list(places)):
        return places_module.places_agent(state)


def test_luxor_and_aswan_both_reach_the_selection():
    result = _run("Luxor, Aswan", 2)

    cities = [detail["city"] for detail in result["selected_place_details"]]
    assert "Luxor" in cities
    assert "Aswan" in cities
    assert result["requires_user_input"] is False


def test_a_week_in_egypt_spreads_the_places_and_reports_omitted_cities():
    places = [
        _place(1, "Khan El-Khalili", "Cairo", "history", 30.0477, 31.2622),
        _place(2, "Egyptian Museum", "Cairo", "museums", 30.0478, 31.2336),
        _place(3, "Giza Pyramids", "Giza", "history", 29.9792, 31.1342),
        _place(4, "Grand Egyptian Museum", "Giza", "museums", 29.9934, 31.1196),
        _place(5, "Karnak", "Luxor", "history", 25.7188, 32.6573),
        _place(6, "Luxor Temple", "Luxor", "history", 25.6995, 32.6391),
        _place(7, "Philae", "Aswan", "history", 24.0258, 32.8844),
        _place(8, "High Dam", "Aswan", "history", 23.9706, 32.8775),
        _place(9, "Bibliotheca Alexandrina", "Alexandria", "culture", 31.2089, 29.9092),
        _place(10, "Qaitbay Citadel", "Alexandria", "history", 31.2135, 29.8855),
        _place(11, "Siwa Oracle", "Siwa Oasis", "history", 29.2032, 25.5195),
    ]

    result = _run("Egypt", 7, places)

    cities = {detail["city"] for detail in result["selected_place_details"]}
    assert {"Cairo", "Giza", "Luxor", "Aswan", "Alexandria"} <= cities
    assert any("Siwa" in warning for warning in result["warnings"])
    # The omitted city must be able to reach the final plan, not only the
    # places stage's internal warning list.
    assert any("Siwa" in warning for warning in result["destination_warnings"])
