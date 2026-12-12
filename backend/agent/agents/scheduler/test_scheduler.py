from datetime import date
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from agent.agents.scheduler.agent import  scheduler_agent


state = {
    "trip_requirements": {
        "destination": "Egypt",
        "accommodation_location": "Cairo",
        "starting_point": "Cairo Tower",
        "start_date": "2026-11-24",
        "duration_days": 3,
        "budget_amount": 1000,
        "budget_currency": "USD",
    },
    "budget_summary": {
        "status": "success",
        "included_places":[
    {
        "place_id": "154ff49d-3024-484e-ad5b-ea2603eceb43",
        "place_name": "Cairo Tower",
        "priority": "must_visit"
    },
    {
        "place_id": "62567d85-4bda-4633-8eda-fb6de861f15a",
        "place_name": "Giza Pyramids",
        "priority": "must_visit"
    },
    {
        "place_id": "af7ce0d8-89b4-418c-9214-db1a4ebb6c3b",
        "place_name": "National Museum of Egyptian Civilization",
        "priority": "optional"
    },
    {
        "place_id": "4030523d-57e9-4493-9bb1-4aa266aef479",
        "place_name": "Baron Empain Palace",
        "priority": "optional"
    },
    {
        "place_id": "3dd75332-25f4-4995-82fe-c55c904f3b32",
        "place_name": "Bibliotheca Alexandrina",
        "priority": "optional"
    },
    {
        "place_id": "ad77ba3d-c0fa-4ffa-9529-a3d83f7a7542",
        "place_name": "Coptic Museum",
        "priority": "optional"
    },
    {
        "place_id": "6e66d9d0-c035-41db-9395-3414a075ca46",
        "place_name": "Grand Egyptian Museum",
        "priority": "must_visit"
    },
    # {
    #     "place_id": "6677d26f-fc4f-4f0c-82b3-e5fcb90fa6ff",
    #     "place_name": "Philae Temple",
    #     "priority": "optional"
    # },
    {
        "place_id": "27d11804-73e5-46df-81f4-f6d094dd2ead",
        "place_name": "Qaitbay Citadel",
        "priority": "optional"
    },
    {
        "place_id": "73cb9dfa-d89b-45a8-b97c-cf8a831f0a00",
        "place_name": "Salah El-Din Citadel",
        "priority": "optional"
    },
    {
        "place_id": "fd3234bc-b857-46ae-97f3-db02668b589e",
        "place_name": "Saqqara Pyramid Complex",
        "priority": "optional"
    }
],
        "excluded_places": [],
    },
}


if __name__ == "__main__":
    result = scheduler_agent(state)
    print(result)


def test_place_name_uses_arabic_when_requested():
    from agent.agents.scheduler.agent import _place_from_database

    record = {
        "id": "place-1",
        "latitude": 25.7188,
        "longitude": 32.6573,
        "name": "Karnak Temple Complex",
        "name_ar": "معبد الكرنك",
        "average_visit": 90,
        "opening_hours": {},
        "hours_status": "unknown",
    }

    assert _place_from_database(record, "must_visit", None, lang="ar").name == "معبد الكرنك"
    assert (
        _place_from_database(record, "must_visit", None, lang="en").name
        == "Karnak Temple Complex"
    )
    # A missing Arabic name falls back to the canonical English name.
    record.pop("name_ar")
    assert _place_from_database(record, "must_visit", None, lang="ar").name == "Karnak Temple Complex"
