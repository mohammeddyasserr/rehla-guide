"""G11: prompt payloads stay small; output is capped."""

from __future__ import annotations

from agent.agents.validation.agent import (
    _MAX_PLAN_RESPONSE_TOKENS,
    _compact_plan_payload,
)
from agent.tools.prompt_budget import estimate_json_tokens


def _sample_data(days: int) -> dict:
    return {
        "currency": "SAR",
        "egp_currency": "EGP",
        "rate_quote": {
            "from_currency": "SAR",
            "to_currency": "EGP",
            "rate": "0.571428",
            "source": "frankfurter",
            "date": "2026-12-11",
            "approximate": False,
        },
        "price_basis": "per_person",
        "traveler_count": 4,
        "budget": {
            "limit": "1000",
            "limit_egp": "571.43",
            "approved_estimate": "560",
            "price_complete": True,
            "gap": "-440",
            "gap_egp": None,
            "remaining": "440",
            "remaining_egp": "251.43",
            "over_budget": False,
        },
        "days": [
            {
                "day": index,
                "date": f"2026-12-{10 + index:02d}",
                "start_time": "08:00",
                "end_time": "16:00",
                "lunch": "12:00–13:00",
                "item_count": 4,
                "visits": [
                    {
                        "place": f"Place {index}-{visit}",
                        "kind": "place",
                        "optional": False,
                        "cost": "140",
                        "cost_egp": "80",
                        "currency": "SAR",
                        "price_status": "priced",
                        "arrive": f"{8 + visit:02d}:00",
                        "leave": f"{9 + visit:02d}:00",
                        "visit_duration_minutes": 60,
                        "opening_status": "known",
                        "travel_from_prev_minutes": 15,
                        "travel_source": "osrm",
                        "notes": None,
                        "warnings": [],
                    }
                    for visit in range(4)
                ],
                "day_total": "560",
                "day_total_egp": "320",
                "day_total_is_partial": False,
                "warnings": [],
            }
            for index in range(1, days + 1)
        ],
        "trip_total": "560",
        "trip_total_egp": "320",
        "confirmed_total": "560",
        "confirmed_total_egp": "320",
        "per_person_total": "140",
        "per_person_total_egp": "80",
        "group_total": "560",
        "group_total_egp": "320",
        "trip_total_is_partial": False,
        "unknown_visit_count": 0,
        "local_equivalent": {"amount": "320", "currency": "EGP"},
        "excluded_costs": [
            "hotels",
            "food",
            "inter_city_transport",
            "activities_with_unknown_price",
        ],
        "travel_source": "osrm",
        "warnings": ["A short note"],
        "warnings_all": ["A short note"],
    }


def test_compact_prompt_is_smaller_for_3_and_7_day_plans() -> None:
    for days in (3, 7):
        full = _sample_data(days)
        compact = _compact_plan_payload(full)
        full_tokens = estimate_json_tokens(full)
        compact_tokens = estimate_json_tokens(compact)
        print(f"{days}-day prompt: {full_tokens} -> {compact_tokens} tokens")
        assert compact_tokens < full_tokens


def test_plan_response_output_is_capped() -> None:
    assert 200 <= _MAX_PLAN_RESPONSE_TOKENS <= 800
