"""G9-G11: complete deterministic plan summary and rate/currency clarity."""

from __future__ import annotations

from agent.agents.validation.agent import (
    _fallback_plan_response,
    _plan_response_data,
    validation_agent,
)

RATE_QUOTE = {
    "from_currency": "SAR",
    "to_currency": "EGP",
    "rate": "0.571428",
    "source": "frankfurter",
    "date": "2026-12-11",
    "approximate": False,
}


def _budget_summary() -> dict:
    return {
        "included_places": [
            {
                "place_id": "museum-1",
                "place_name": "City Museum",
                "place_name_ar": "متحف المدينة",
                "priority": "must_visit",
                "total_cost": 560,
                "priced": True,
                "price_status": "priced",
                "currency": "SAR",
            }
        ],
        "excluded_places": [],
        "estimated_total_cost": 560,
        "estimated_total": 560,
        "confirmed_total": 560,
        "confirmed_total_egp": 320,
        "currency": "SAR",
        "price_complete": True,
        "traveler_count": 4,
        "group_total": 560,
        "per_person_total": 140,
        "group_total_egp": 320,
        "per_person_total_egp": 80,
        "budget_limit": 1000,
        "budget_limit_egp": 571.43,
        "budget_gap": -440,
        "budget_remaining": 440,
        "budget_remaining_egp": 251.43,
        "over_budget": False,
        "rate_quote": dict(RATE_QUOTE),
        "excluded_costs": [
            "hotels",
            "food",
            "inter_city_transport",
            "activities_with_unknown_price",
        ],
        "budget_warnings": [
            "3 place(s) have no known ticket price; the trip total is partial.",
            "No start date was provided, so the trip starts tomorrow.",
            "Ticket prices use the foreign-visitor rate because no nationality was provided.",
        ],
    }


def _trip_plan() -> dict:
    return {
        "hotel": {"latitude": 30.0, "longitude": 31.0},
        "days": [
            {
                "day": 1,
                "date": "2026-12-15",
                "start_time": "08:00",
                "end_time": "10:00",
                "back_at_hotel": "10:00",
                "item_count": 1,
                "stops": [
                    {
                        "place_id": "museum-1",
                        "place_name": "City Museum",
                        "arrive": "08:30",
                        "leave": "09:30",
                        "visit_duration": 60,
                        "travel_from_prev_min": 0,
                        "kind": "place",
                        "opening_status": "known",
                        "warnings": [],
                    }
                ],
                "warnings": [],
            }
        ],
        "warnings": [],
    }


def _state(lang: str = "en") -> dict:
    return {
        "trip_requirements": {
            "start_date": "2026-12-15",
            "duration_days": 1,
            "budget_amount": 1000,
            "budget_currency": "SAR",
        },
        "budget_summary": _budget_summary(),
        "selected_places": [{"id": "museum-1", "priority": "must_visit"}],
        "trip_plan": _trip_plan(),
        "agent_results": {
            name: {"status": "success"}
            for name in ("collector", "places", "budget", "scheduler")
        },
        "response_language": lang,
    }


def _response_data(lang: str = "en") -> dict:
    summary = _budget_summary()
    plan = _trip_plan()
    included = {place["place_id"]: place for place in summary["included_places"]}
    return _plan_response_data(
        plan["days"],
        included,
        summary["currency"],
        summary["budget_limit"],
        summary["estimated_total_cost"],
        trip_plan=plan,
        budget_summary=summary,
        lang=lang,
    )


def test_plan_response_data_carries_rate_basis_group_and_dual_amounts() -> None:
    data = _response_data("en")

    assert data["rate_quote"]["from_currency"] == "SAR"
    assert data["rate_quote"]["to_currency"] == "EGP"
    assert data["price_basis"] == "per_person"
    assert data["traveler_count"] == 4
    assert data["per_person_total"] == "140"
    assert data["per_person_total_egp"] == "80"
    assert data["group_total"] == "560"
    assert data["group_total_egp"] == "320"
    assert data["days"][0]["visits"][0]["cost_egp"] == "80"
    assert data["budget"]["over_budget"] is False
    assert data["budget"]["remaining"] == "440"
    assert data["excluded_costs"]


def test_plan_response_caps_user_facing_warnings_at_three() -> None:
    data = _response_data("en")

    assert len(data["warnings"]) <= 3
    assert len(data["warnings_all"]) >= len(data["warnings"])


def test_deterministic_summary_has_every_required_section_in_english() -> None:
    text = _fallback_plan_response(_response_data("en"), "en")

    assert "1 SAR = 0.571428 EGP — Frankfurter, 2026-12-11" in text
    assert "Prices are per person" in text
    assert "Per person: 140 SAR (≈ 80 EGP); group for 4 travelers: 560 SAR (≈ 320 EGP)." in text
    assert "Your budget is 1000 SAR" in text
    assert "Not included: hotels, food, inter-city transport" in text
    # The chat reply is a summary, not a day-by-day dump.
    assert len([line for line in text.splitlines() if line.strip()]) <= 6


def test_deterministic_summary_is_arabic_for_arabic_users() -> None:
    text = _fallback_plan_response(_response_data("ar"), "ar")

    assert "سعر الصرف: 1 SAR = 0.571428 جنيه مصري" in text
    assert "إجمالي الفرد: 140 SAR" in text
    assert "إجمالي المجموعة لعدد 4 مسافرين" in text
    assert "غير مشمول: الإقامة والطعام" in text
    assert "متحف المدينة" in text
    # No untranslated English section labels leak into the Arabic summary.
    assert "Per-person total" not in text
    assert "Not included" not in text
    assert len([line for line in text.splitlines() if line.strip()]) <= 6


def test_rate_limit_failure_returns_complete_plan_and_summary(monkeypatch) -> None:
    def rate_limited(*args, **kwargs):
        raise RuntimeError("429 rate limit; please try again later")

    monkeypatch.setattr("agent.agents.validation.agent.ask", rate_limited)
    result = validation_agent(_state("en"), groq_client=object())

    assert result["plan_valid"] is True
    assert result["last_plan_response"] == result["response"]
    assert "Per person:" in result["response"]
    assert "group for 4 travelers" in result["response"]
    assert "Not included" in result["response"]


def test_timeout_failure_returns_complete_plan_and_summary(monkeypatch) -> None:
    def timed_out(*args, **kwargs):
        raise TimeoutError("provider timed out")

    monkeypatch.setattr("agent.agents.validation.agent.ask", timed_out)
    result = validation_agent(_state("ar"), groq_client=object())

    assert result["plan_valid"] is True
    assert "إجمالي الفرد" in result["response"]
    assert "سعر الصرف" in result["response"]


def test_malformed_output_is_replaced_by_the_deterministic_summary(monkeypatch) -> None:
    monkeypatch.setattr(
        "agent.agents.validation.agent.ask",
        lambda *args, **kwargs: "I cannot help with that.",
    )
    result = validation_agent(_state("en"), groq_client=object())

    assert result["plan_valid"] is True
    assert "Per person:" in result["response"]
    assert "I cannot help" not in result["response"]
