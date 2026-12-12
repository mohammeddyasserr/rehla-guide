"""G5: plan show/edit/refresh/info routing through the deterministic router.

The router normally uses the LLM for intent classification. These tests run it
with no client, so they exercise the deterministic fallback that must keep a
generated plan and its slots intact.
"""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.orchestrator import agent as orchestrator_module  # noqa: E402


REQUIREMENTS = {
    "destination": "Cairo",
    "cities": ["Cairo"],
    "duration_days": 3,
    "traveler_count": 2,
    "children_count": 0,
    "start_date": "2099-01-01",
    "nationality": "foreigner",
    "interests": ["museums"],
}

PLAN_STATE = {
    "response_language": "ar",
    "trip_requirements": REQUIREMENTS,
    "trip_plan": {"days": [{"day": 1, "stops": []}]},
    "plan_valid": True,
    "last_plan_response": "CURRENT PLAN TEXT",
    "budget_summary": {
        "included_places": [
            {"place_id": "1", "place_name": "Egyptian Museum"},
        ]
    },
    "missing_information": [],
}


def _route(text, *, with_plan=True, requirements=None):
    state = {
        **PLAN_STATE,
        **({"trip_requirements": requirements} if requirements is not None else {}),
    }
    if not with_plan:
        state = {
            "response_language": "ar",
            "trip_requirements": requirements or {},
            "missing_information": [],
        }
    state["messages"] = [{"role": "user", "content": text}]
    return orchestrator_module._route_turn(state, None)


def test_show_phrases_are_not_change_requests():
    text = "اديني خطه لمده 3 ايام بالاماكن الي اروحها و ايه الانشطه الي اعملها"
    assert orchestrator_module._asks_to_show_plan(text)
    assert not orchestrator_module._asks_for_change(text)


def test_plan_request_with_existing_plan_shows_it_without_changing_anything():
    text = "اديني خطه لمده 3 ايام بالاماكن الي اروحها و ايه الانشطه الي اعملها"

    first = _route(text)
    second = _route(text)

    for result in (first, second):
        assert result["workflow_type"] == "revise"
        assert result["show_current_plan"] is True
        assert result["force_places_rerun"] is False
        assert result["clarification_prompt"] is None
        assert result["trip_updates"] == {}
        # Never "what would you like to change?" when the user asked for the plan.
        assert not result.get("clarification_prompt")


def test_all_places_in_named_cities_rescopes_and_reruns_places():
    result = _route("طيب انا عاوز الخطه يبقى فيها كل اماكن الاقصر و اسوان")

    assert result["workflow_type"] == "revise"
    assert result["show_current_plan"] is False
    assert result["force_places_rerun"] is True
    assert result["clarification_prompt"] is None
    assert result["trip_updates"]["destination"] == "Luxor, Aswan"
    assert result["trip_updates"]["interests"] == []


def test_duration_change_is_executed_not_clarified():
    result = _route("غير ل 5 ايام")

    assert result["workflow_type"] == "revise"
    assert result["trip_updates"]["duration_days"] == 5
    assert result["clarification_prompt"] is None


def test_explicit_place_addition_is_executed():
    result = _route("ضيف خان الخليلي")

    assert result["workflow_type"] == "revise"
    assert result["clarification_prompt"] is None
    assert "خان الخليلي" in result["itinerary_edits"].get("add_places", [])


def test_info_questions_mid_plan_route_to_rag_and_keep_slots():
    for text in (
        "والأسعار؟",
        "prices?",
        "هل احتاج فيزا؟",
        "كم سعر تذكرة الكرنك؟",
    ):
        result = _route(text)

        assert result["workflow_type"] == "rag", text
        assert result["trip_updates"] == {}, text
        # The plan fields are not part of the turn output, so the existing
        # plan and requirements survive untouched.
        for key in ("trip_requirements", "trip_plan", "plan_valid", "selected_places"):
            assert key not in result


def test_new_trip_request_asks_only_for_the_missing_required_slots():
    result = _route("عاوز رحله للاقصر و اسوان", with_plan=False)

    assert result["workflow_type"] == "plan"
    assert result["trip_updates"]["destination"] == "Luxor, Aswan"
    assert "duration_days" not in result["trip_updates"]
    assert "traveler_count" not in result["trip_updates"]
    assert result["clarification_prompt"] is None


def test_generic_sightseeing_beats_a_model_sightseeing_interest():
    # The model can turn "tourist attractions" into the literal category
    # "sightseeing". The deterministic reading (no preference, all places)
    # must win so the city search is not filtered to nothing.
    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator.agent import (
        OrchestratorDecision,
        _normalize_decision,
    )

    decision = OrchestratorDecision(
        intent="plan",
        trip_updates=TripRequirements(
            destination="Aswan", interests=["sightseeing"]
        ),
    )
    text = (
        "و عاوز اشوف كل المعالم السياحيه في الاقصر و اسوان لمده 3 ايام"
    )

    _intent, updates, _question = _normalize_decision(decision, text, {})

    assert updates["interests"] == []
    assert updates["destination"] == "Luxor, Aswan"


def test_city_name_is_not_added_as_an_itinerary_place(monkeypatch):
    from unittest.mock import patch

    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator.agent import (
        ItineraryEdits,
        OrchestratorDecision,
    )

    decision = OrchestratorDecision(
        intent="plan",
        trip_updates=TripRequirements(),
        itinerary_edits=ItineraryEdits(add_places=["Luxor"]),
    )
    state = {
        **PLAN_STATE,
        "messages": [
            {
                "role": "user",
                "content": "طيب انا عاوز الخطه يبقى فيها كل اماكن الاقصر و اسوان",
            }
        ],
    }

    with patch.object(orchestrator_module, "ask", return_value=decision):
        result = orchestrator_module._route_turn(state, object())

    assert not result["itinerary_edits"].get("add_places")
    assert result["force_places_rerun"] is True
    assert result["trip_updates"]["destination"] == "Luxor, Aswan"


LUXOR_ASWAN = {
    **REQUIREMENTS,
    "destination": "Luxor, Aswan",
    "cities": ["Luxor", "Aswan"],
    "duration_days": 4,
}


def _route_pending(answer, pending, requirements=None):
    state = {
        **PLAN_STATE,
        "trip_requirements": requirements or LUXOR_ASWAN,
        "pending_clarification": pending,
        "messages": [{"role": "user", "content": answer}],
    }
    return orchestrator_module._route_turn(state, None)


def test_mixed_places_question_and_new_city_plan_asks_one_scope_question():
    # The exact live turn: a knowledge request plus "and make me a plan too"
    # for cities outside the stored Luxor/Aswan plan.
    text = "طيب عاوز اعرف المعالم السياحيه الي في الجيزه و القاهره و اعملي خطه بردو"

    result = _route(text, requirements=LUXOR_ASWAN)

    assert result["workflow_type"] == "clarify"
    pending = result["pending_clarification"]
    assert pending["kind"] == "plan_scope"
    assert pending["cities"] == ["Giza", "Cairo"]
    assert result["clarification_prompt"]
    assert "الجيزة" in result["clarification_prompt"]
    assert "القاهرة" in result["clarification_prompt"]
    # Nothing was replaced yet: the old plan is untouched.
    assert result["trip_updates"] == {}


def test_scope_answer_add_merges_and_unclear_answer_starts_a_new_plan():
    text = "طيب عاوز اعرف المعالم السياحيه الي في الجيزه و القاهره و اعملي خطه بردو"
    pending = _route(text, requirements=LUXOR_ASWAN)["pending_clarification"]

    added = _route_pending("أضفها للخطة", pending)
    assert added["workflow_type"] == "plan"
    assert added["trip_updates"]["destination_op"] == "merge"
    assert added["trip_updates"]["cities"] == ["Giza", "Cairo"]

    # No explicit choice defaults to a new plan for the named cities.
    unclear = _route_pending("ايوة", pending)
    assert unclear["workflow_type"] == "plan"
    assert unclear["trip_updates"]["destination_op"] == "replace"
    assert unclear["trip_updates"]["cities"] == ["Giza", "Cairo"]

    explicit_new = _route_pending("خطة جديدة", pending)
    assert explicit_new["workflow_type"] == "plan"
    assert explicit_new["trip_updates"]["destination_op"] == "replace"


def test_explicit_add_or_new_plan_word_skips_the_scope_question():
    add = _route("أضف الجيزة والقاهرة إلى الخطة", requirements=LUXOR_ASWAN)
    assert add["clarification_prompt"] is None
    assert add["trip_updates"]["destination_op"] == "merge"
    assert add["trip_updates"]["cities"] == ["Giza", "Cairo"]

    new = _route("اعمل خطة جديدة في الجيزة والقاهرة", requirements=LUXOR_ASWAN)
    assert new["clarification_prompt"] is None
    assert new["trip_updates"]["destination_op"] == "replace"
    assert new["trip_updates"]["cities"] == ["Giza", "Cairo"]


def test_scope_answer_words_are_read_robustly():
    wants_add = orchestrator_module._scope_answer_wants_add
    assert wants_add("أضفها") is True
    assert wants_add("ضيف كمان القاهرة") is True
    assert wants_add("بردو") is True
    assert wants_add("خطة جديدة") is False
    assert wants_add("start over") is False
    assert wants_add("مش عارف") is False

