"""A generic interest must not read as "this city has no places".

A model can return free-text interests such as "tourist attractions" or
"أماكن سياحية". Those are not stored categories, so the strict category search
returned nothing and the agent told the traveller there were no matching places
in Luxor. The fallback sightseeing set must run even when the first search was
empty.
"""

import os
import sys
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.places import agent as places_module  # noqa: E402
from agent.tools.places_tools import category_matches  # noqa: E402


def _place(index, name, name_ar, category):
    return {
        "id": str(index),
        "external_id": f"luxor_{index}",
        "name": name,
        "name_ar": name_ar,
        "city": "Luxor",
        "category": category,
        "ticket_price": {"foreigner_adult": {"amount": 100, "currency": "EGP"}},
        "opening_hours": {"monday": {"open": "08:00", "close": "17:00"}},
        "average_visit": 90,
        "price_status": "known",
        "hours_status": "derived",
    }


PLACES = [
    _place(1, "Karnak Temple", "معبد الكرنك", {"main": "historical", "subcategories": ["history", "archaeology"]}),
    _place(2, "Luxor Temple", "معبد الأقصر", {"main": "historical", "subcategories": ["history", "photography"]}),
    _place(3, "Valley of the Kings", "وادي الملوك", {"main": "historical", "subcategories": ["archaeology"]}),
    _place(4, "Luxor Museum", "متحف الأقصر", {"main": "cultural", "subcategories": ["museums", "culture"]}),
    _place(5, "Temple of Hatshepsut", "معبد حتشبسوت", {"main": "historical", "subcategories": ["architecture", "history"]}),
]


def _search(name=None, city=None, category=None, day=None, open_at=None):
    return [place for place in PLACES if category_matches(category, place["category"])]


def _run(interests, places=PLACES):
    state = {
        "response_language": "ar",
        "trip_requirements": {
            "destination": "Luxor",
            "duration_days": 3,
            "traveler_count": 2,
            "interests": interests,
        },
    }
    search = lambda **kwargs: [p for p in _search(**kwargs) if p in places]  # noqa: E731
    with patch.object(places_module, "get_places", lambda city=None: list(places)), patch.object(
        places_module, "search_places", search
    ):
        return places_module.places_agent(state)


def test_generic_english_interest_falls_back_to_the_city_sightseeing():
    result = _run(["tourist attractions"])
    assert result["requires_user_input"] is False
    assert result["response"] is None
    assert len(result["selected_places"]) == len(PLACES)


def test_generic_arabic_interest_falls_back_to_the_city_sightseeing():
    result = _run(["أماكن سياحية"])
    assert result["requires_user_input"] is False
    assert len(result["selected_places"]) == len(PLACES)


def test_no_preference_still_builds_a_plan_from_sightseeing_places():
    result = _run([])
    assert result["requires_user_input"] is False
    assert len(result["selected_places"]) == len(PLACES)


def test_a_city_without_places_still_asks_for_help():
    result = _run(["tourist attractions"], places=[])
    assert result["requires_user_input"] is True
    assert "لم أجد أماكن" in str(result["response"])
