from agent.agents.validation.agent import validation_agent


def _valid_state() -> dict:
    return {
        "trip_requirements": {
            "start_date": "2026-11-24",
            "duration_days": 1,
        },
        "budget_summary": {
            "included_places": [
                {
                    "place_id": "museum-1",
                    "place_name": "City Museum",
                    "priority": "must_visit",
                    "total_cost": 25,
                },
            ],
            "excluded_places": [],
            "estimated_total_cost": 25,
            "currency": "USD",
        },
        "selected_places": [
            {"id": "museum-1", "priority": "must_visit"},
        ],
        "trip_plan": {
            "hotel": {"latitude": 30.0, "longitude": 31.0},
            "days": [
                {
                    "day": 1,
                    "date": "2026-11-24",
                    "stops": [
                        {
                            "place_id": "museum-1",
                            "name": "City Museum",
                            "arrive": "08:30",
                            "leave": "10:00",
                            "travel_from_prev_min": 30,
                        },
                    ],
                    "back_at_hotel": "10:15",
                },
            ],
        },
        "agent_results": {
            "collector": {"status": "success"},
            "places": {"status": "success"},
            "budget": {"status": "success"},
            "scheduler": {"status": "success"},
        },
    }


def test_validation_agent_accepts_a_valid_plan() -> None:
    result = validation_agent(_valid_state())

    assert result["plan_valid"] is True
    assert result["validation_errors"] == []
    assert result["agent_results"]["validation"]["status"] == "success"


def test_validation_agent_uses_llm_to_write_time_free_plan_response(monkeypatch) -> None:
    state = _valid_state()
    called = {}

    def fake_ask(system_prompt, user_message, **kwargs):
        called["system_prompt"] = system_prompt
        called["user_message"] = user_message
        called["kwargs"] = kwargs
        return "Day 1 (2026-11-24): City Museum costs 25 USD. Day total: 25 USD. Trip total: 25 USD."

    monkeypatch.setattr("agent.agents.validation.agent.ask", fake_ask)
    result = validation_agent(state, groq_client=object())

    assert result["response"].startswith("Day 1")
    assert "08:30" not in called["user_message"]
    assert "10:00" not in called["user_message"]
    assert '"day_total": "25"' in called["user_message"]
    assert '"trip_total": "25"' in called["user_message"]
    assert '"approved_estimate": "25"' in called["user_message"]
    assert "Never mention arrival, departure, or other times." in called["system_prompt"]
    assert called["kwargs"]["groq_client"] is not None


def test_validation_agent_rejects_missing_must_visit_place() -> None:
    state = _valid_state()
    state["trip_plan"]["days"][0]["stops"] = []

    result = validation_agent(state)

    assert result["plan_valid"] is False
    assert any("must-visit place museum-1 is missing" in error for error in result["validation_errors"])


def test_validation_agent_rejects_impossible_stop_timing() -> None:
    state = _valid_state()
    state["trip_plan"]["days"][0]["stops"][0]["arrive"] = "08:20"

    result = validation_agent(state)

    assert result["plan_valid"] is False
    assert any("arrives before" in error for error in result["validation_errors"])


def test_validation_agent_rejects_wrong_day_count_and_coordinates() -> None:
    state = _valid_state()
    state["trip_requirements"]["duration_days"] = 2
    state["trip_plan"]["hotel"]["latitude"] = 120

    result = validation_agent(state)

    assert result["plan_valid"] is False
    assert any("must contain 2 days" in error for error in result["validation_errors"])
    assert any("latitude is out of range" in error for error in result["validation_errors"])


def test_validation_agent_rejects_duplicate_places() -> None:
    state = _valid_state()
    duplicate = dict(state["trip_plan"]["days"][0]["stops"][0])
    duplicate.update({"arrive": "10:30", "leave": "12:00", "travel_from_prev_min": 15})
    state["trip_plan"]["days"][0]["stops"].append(duplicate)

    result = validation_agent(state)

    assert result["plan_valid"] is False
    assert any("museum-1 is duplicated" in error for error in result["validation_errors"])
    assert result["retry_scheduler"] is True


def test_validation_agent_checks_budget_totals_and_limit() -> None:
    state = _valid_state()
    state["trip_requirements"]["budget_amount"] = 50
    state["budget_summary"]["included_places"][0]["total_cost"] = "60"
    state["budget_summary"]["estimated_total_cost"] = 60

    result = validation_agent(state)

    assert result["plan_valid"] is False
    assert any("exceed the requested budget" in error for error in result["validation_errors"])
    assert result["requires_user_input"] is True
    assert result["retry_scheduler"] is False


def test_validation_agent_retries_scheduler_only_once() -> None:
    state = _valid_state()
    state["trip_requirements"]["duration_days"] = 2

    first_result = validation_agent(state)
    assert first_result["retry_scheduler"] is True
    assert first_result["validation_retries"] == 1

    second_result = validation_agent({**state, **first_result})
    assert second_result["retry_scheduler"] is False
    assert second_result["requires_user_input"] is True


def test_validation_agent_rejects_failed_upstream_agent() -> None:
    state = _valid_state()
    state["agent_results"]["places"]["status"] = "failed"

    result = validation_agent(state)

    assert result["plan_valid"] is False
    assert any("places agent did not complete successfully" in error for error in result["validation_errors"])
    assert result["requires_user_input"] is True
    assert result["retry_scheduler"] is False


def test_validation_agent_rejects_unaccounted_place_selection() -> None:
    state = _valid_state()
    state["selected_places"].append({"id": "second-place", "priority": "optional"})

    result = validation_agent(state)

    assert result["plan_valid"] is False
    assert any("second-place is missing from the budget result" in error for error in result["validation_errors"])
    assert result["requires_user_input"] is True