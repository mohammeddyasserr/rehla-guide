"""Collector merge/clarification behaviour (no network)."""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from datetime import date, timedelta

from agent.agents.collector import agent as collector_module  # noqa: E402


def _collect(state, monkeypatch):
    monkeypatch.setattr(
        collector_module,
        "geocode_location",
        lambda name, context=None: {"name": name, "lat": 30.0, "lng": 31.0},
    )
    return collector_module.create_collector_agent()(state)


def test_arabic_summary_uses_singular_and_dual_forms():
    summary = collector_module._known_summary(
        {
            "destination": "Cairo",
            "duration_days": 1,
            "traveler_count": 1,
            "budget_amount": 10,
            "budget_currency": "EGP",
        },
        "ar",
    )
    assert "يوم واحد" in summary
    assert "مسافر واحد" in summary
    assert "1 مسافرين" not in summary
    assert collector_module._travelers_text("ar", 2) == "مسافران"
    assert collector_module._travelers_text("ar", 4) == "4 مسافرين"


def test_destination_defaults_the_starting_point(monkeypatch):
    # A 3-day Luxor request should not ask "Where would you like to start
    # your trip from?"; the trip starts in Luxor unless stated otherwise.
    result = _collect(
        {
            "response_language": "en",
            "trip_updates": {"destination": "Luxor", "duration_days": 3},
        },
        monkeypatch,
    )

    assert result["trip_requirements"]["starting_point"]["name"] == "Luxor"
    assert "starting_point" not in result["missing_information"]


def test_clarification_is_grouped_and_acknowledges_known_details(monkeypatch):
    result = _collect(
        {"response_language": "en", "trip_updates": {"destination": "Cairo"}},
        monkeypatch,
    )

    message = result["clarification_prompt"]
    assert message.startswith("Got it — Cairo.")
    assert "• How many days will your trip last?" in message
    assert "• How many people are traveling?" in message
    # G4: only cities, duration, and travellers are required. Everything else
    # has a safe default and must not become a blocking question.
    assert "budget" not in message.lower()
    assert "currency" not in message.lower()
    assert "nationality" not in message.lower()
    assert "When will your trip start?" not in message
    assert "starting your trip from" not in message
    assert "interested in" not in message


def test_arabic_clarification_uses_the_arabic_city_name(monkeypatch):
    result = _collect(
        {"response_language": "ar", "trip_updates": {"destination": "Cairo"}},
        monkeypatch,
    )

    message = result["clarification_prompt"]
    assert "القاهرة" in message
    assert "Cairo" not in message


def test_required_slots_get_safe_defaults(monkeypatch):
    # G4: only destination, duration, and travellers are required. Everything
    # else is defaulted instead of asked, so the plan can be generated now.
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    result = _collect(
        {
            "response_language": "en",
            "trip_updates": {
                "destination": "Cairo",
                "duration_days": 3,
                "traveler_count": 2,
            },
        },
        monkeypatch,
    )

    requirements = result["trip_requirements"]
    assert requirements["start_date"] == tomorrow
    assert requirements["start_date_assumed"] is True
    assert requirements["nationality"] == "foreigner"
    assert requirements["nationality_assumed"] is True
    assert requirements["interests"] == []
    assert requirements["children_count"] == 0
    assert requirements["starting_point"]["name"] == "Cairo"
    assert result["missing_information"] == []
    assert result["requires_user_input"] is False
    assert result["clarification_prompt"] is None


def test_a_filled_required_slot_is_never_asked_again(monkeypatch):
    result = _collect(
        {
            "response_language": "en",
            "trip_requirements": {"destination": "Luxor", "duration_days": 3},
            "trip_updates": {},
        },
        monkeypatch,
    )

    message = result["clarification_prompt"]
    assert "How many days will your trip last?" not in message
    assert "How many people are traveling?" in message
    # One short message, only the one missing required detail.
    assert message.count("•") == 1
    assert result["missing_information"] == ["traveler_count"]
    assert result["requires_user_input"] is True


def test_latest_duration_wins_and_is_reported(monkeypatch):
    result = _collect(
        {
            "response_language": "en",
            "trip_requirements": {
                "destination": "Cairo",
                "duration_days": 2,
                "traveler_count": 2,
            },
            "trip_updates": {"duration_days": 3},
        },
        monkeypatch,
    )

    assert result["trip_requirements"]["duration_days"] == 3
    assert "3 days" in collector_module._known_summary(
        result["trip_requirements"], "en"
    )


def test_new_plan_recomputes_the_default_starting_point(monkeypatch):
    # D6 regression: after a Luxor plan, "start a new plan" for Cairo must not
    # keep Luxor as the starting point. Every Cairo visit would be unreachable
    # and the plan would silently drop them all.
    base = _collect(
        {
            "response_language": "en",
            "trip_updates": {
                "destination": "Luxor",
                "duration_days": 3,
                "traveler_count": 2,
            },
        },
        monkeypatch,
    )
    assert base["trip_requirements"]["starting_point"]["name"] == "Luxor"
    assert base["trip_requirements"]["starting_point_assumed"] is True

    result = _collect(
        {
            "response_language": "en",
            "trip_requirements": base["trip_requirements"],
            "trip_updates": {
                "cities": ["Cairo"],
                "destination_op": "replace",
                "duration_days": 3,
                "traveler_count": 2,
            },
        },
        monkeypatch,
    )

    assert result["trip_requirements"]["starting_point"]["name"] == "Cairo"
    assert result["trip_requirements"]["cities"] == ["Cairo"]


def test_explicit_starting_point_survives_a_new_plan(monkeypatch):
    # A starting point the traveller actually stated is a preference, not a
    # derived default, so replacing the destination must keep it.
    result = _collect(
        {
            "response_language": "en",
            "trip_requirements": {
                "cities": ["Luxor"],
                "destination": "Luxor",
                "duration_days": 3,
                "traveler_count": 2,
                "starting_point": {"name": "Aswan", "latitude": 24.09, "longitude": 32.9},
            },
            "trip_updates": {
                "cities": ["Cairo"],
                "destination_op": "replace",
                "duration_days": 3,
                "traveler_count": 2,
            },
        },
        monkeypatch,
    )

    assert result["trip_requirements"]["starting_point"]["name"] == "Aswan"
    assert result["trip_requirements"]["cities"] == ["Cairo"]

