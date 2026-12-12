"""LLM-outage routing: recommendations must not become planning questionnaires.

These tests exercise the deterministic fallback used when the orchestrator
cannot reach the provider. They use the real graph with no Groq client (or a
client that always raises), so no network or credentials are needed.
"""

import os
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite://")

from langgraph.checkpoint.memory import MemorySaver

from agent.agents.orchestrator.agent import (
    _edit_phrase,
    _fallback_route,
    _normalize_decision,
)
from agent.graph.main_graph import create_graph
from agent.i18n import t


class _ExplodingCompletions:
    def create(self, **kwargs):
        raise RuntimeError("provider is down")


class _ExplodingClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=_ExplodingCompletions())


def _invoke(text, *, client=None, thread="fallback", state=None):
    graph = create_graph(MemorySaver(), groq_client=client, embedder=None)
    payload = {"messages": [{"role": "user", "content": text}], **(state or {})}
    return graph.invoke(payload, config={"configurable": {"thread_id": thread}})


def test_fallback_route_classification_table():
    cases = {
        "Recommend the top attractions in Cairo.": "rag",
        "رشحلي أهم الأماكن السياحية في القاهرة.": "rag",
        "What is the history of the pyramids?": "rag",
        "هل أحتاج فيزا للسفر إلى مصر؟": "rag",
        "ما أفضل وقت لزيارة الأقصر؟": "rag",
        "عاوز اعرف عن الاماكن الاثريه في الاقصر": "rag",
        "عايز اعرف عن الاثار في اسوان": "rag",
        "Plan a 4-day trip to Aswan.": "plan",
        "Plan 3 days in Luxor for 2 travelers and include the must-see sights.": "plan",
        "Which are the must-see sights in Luxor for 3 days?": "rag",
        "خطط لرحلة 3 أيام في القاهرة بميزانية 5000 جنيه.": "plan",
        "أريد السفر إلى أسوان لمدة 4 أيام.": "plan",
        "عاوز اعرف خطة 3 ايام في الاقصر": "plan",
        "مرحبا": "end",
        "شكرا جزيلا": "end",
        "Cairo": "end",
    }
    for text, expected in cases.items():
        actual = _fallback_route(text)[0]
        assert actual == expected, text


def test_luxor_antiquities_question_is_answered_when_model_is_down():
    # The real chat's opening turn was "عاوز اعرف عن الاماكن الاثريه في الاقصر".
    # During an outage it fell to the generic help message instead of the guide.
    result = _invoke(
        "عاوز اعرف عن الاماكن الاثريه في الاقصر", thread="fallback-antiquities"
    )

    assert result["workflow_type"] == "rag"
    assert result["response"] != t("ar", "fallback_help")
    assert result["knowledge_answer"] is not None


def test_short_followup_questions_route_to_rag_during_outage():
    # "والأسعار؟" / "والمواعيد؟" are follow-up questions. The trailing "؟"
    # used to be stripped before scoring and the "وال" prefix hid the knowledge
    # word, so these fell through to the generic help message.
    for text in ("والأسعار؟", "والمواعيد؟", "و الأسعار؟", "prices?", "opening hours?"):
        assert _fallback_route(text)[0] == "rag", text


def test_price_followup_in_a_chat_is_not_the_generic_help_during_outage():
    result = _invoke("والأسعار؟", thread="fallback-followup")

    assert result["workflow_type"] == "rag"
    assert result["response"] != t("ar", "fallback_help")
    assert result["knowledge_answer"] is not None


def test_short_reply_to_pending_trip_question_is_an_answer():
    state = {
        "missing_information": ["interests"],
        "response": "ما الذي تهتم برؤيته أو القيام به؟",
    }
    for answer in ("أماكن سياحية", "تاريخ", "متحف", "أماكن تاريخية"):
        assert _fallback_route(answer, state)[0] == "plan", answer

    state = {
        "missing_information": ["traveler_count"],
        "response": "كم عدد المسافرين؟",
    }
    for answer in ("5", "شخصين", "أنا ومراتي"):
        assert _fallback_route(answer, state)[0] == "plan", answer


def test_knowledge_questions_still_go_to_rag_while_a_detail_is_pending():
    state = {
        "missing_information": ["interests"],
        "response": "ما الذي تهتم برؤيته أو القيام به؟",
    }
    for question in (
        "هل أحتاج فيزا لمصر؟",
        "إيه سعر تذكرة الكرنك؟",
        "فين أروح في الأقصر؟",
        "ما أفضل وقت لزيارة الأقصر؟",
        "رشحلي أهم الأماكن السياحية في القاهرة.",
    ):
        assert _fallback_route(question, state)[0] == "rag", question


def test_normalize_decision_uses_fallback_intent():
    assert _normalize_decision(None, "Recommend the best places in Cairo.") == (
        "rag",
        {},
        "Recommend the best places in Cairo.",
    )
    assert _normalize_decision(None, "Plan a 3-day trip to Cairo.")[0] == "plan"


def test_recommendation_goes_to_rag_not_planning_during_outage():
    result = _invoke("Recommend the best places to visit in Cairo.")

    assert result["workflow_type"] == "rag"
    assert result["knowledge_answer"] == t("en", "rag_failed")
    assert result["clarification_prompt"] is None
    assert result["requires_user_input"] is False


def test_arabic_places_recommendation_goes_to_rag_during_outage():
    result = _invoke("رشحلي أهم الأماكن السياحية في القاهرة.")

    assert result["workflow_type"] == "rag"
    assert result["response_language"] == "ar"
    assert result["knowledge_answer"] == t("ar", "rag_failed")
    assert result["clarification_prompt"] is None
    assert result["requires_user_input"] is False


def test_planning_request_still_asks_for_details_during_outage():
    result = _invoke("Plan a 3-day trip to Cairo with a 5000 EGP budget.")

    assert result["workflow_type"] == "plan"
    assert result["requires_user_input"] is True
    assert result["clarification_prompt"]
    assert result["knowledge_answer"] is None


def test_arabic_planning_request_still_asks_for_details_during_outage():
    result = _invoke("خطط لرحلة 3 أيام في القاهرة بميزانية 5000 جنيه.")

    assert result["workflow_type"] == "plan"
    assert result["requires_user_input"] is True
    assert result["clarification_prompt"]


def test_country_week_request_plans_during_outage():
    # "أسبوع ... المعالم السياحية ... مصر كلها" contains knowledge words, but
    # it states a duration and a country destination. An outage sent this to
    # the guide instead of building a plan.
    result = _invoke("عاوز اسبوع اروح فيه المعالم السياحيه بتاعه مصر كلها")

    assert result["workflow_type"] == "plan"
    assert result["trip_updates"]["destination"] == "Egypt"
    assert result["trip_updates"]["duration_days"] == 7
    assert result["knowledge_answer"] is None


def test_small_talk_returns_safe_message_during_outage():
    result = _invoke("مرحبا")

    assert result["workflow_type"] == "end"
    assert result["response"] == t("ar", "fallback_greeting")
    assert result["clarification_prompt"] is None
    assert result["requires_user_input"] is False


def test_ambiguous_message_does_not_enter_planning_during_outage():
    result = _invoke("Cairo")

    assert result["workflow_type"] == "end"
    assert result["response"] == t("en", "fallback_help")
    assert result["clarification_prompt"] is None


def test_removing_a_place_does_not_add_an_interest():
    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator.agent import ItineraryEdits, OrchestratorDecision

    decision = OrchestratorDecision(
        intent="plan",
        trip_updates=TripRequirements(interests=["museums"]),
        itinerary_edits=ItineraryEdits(remove_places=["Egyptian Museum"]),
    )
    state = {
        "trip_requirements": {
            "destination": "Cairo",
            "interests": ["history"],
            "budget_summary": {
                "included_places": [
                    {
                        "place_id": "p1",
                        "place_name": "Egyptian Museum",
                        "place_name_ar": "المتحف المصري بالتحرير",
                    }
                ]
            },
        },
        "missing_information": [],
    }
    _, updates, _ = _normalize_decision(
        decision,
        "احذف المتحف المصري من الخطة",
        state,
        {
            "remove_places": ["Egyptian Museum"],
            "_edited_phrases": ["المتحف المصري"],
        },
    )
    assert "interests" not in updates


def test_short_answer_to_pending_question_continues_planning_during_outage():
    result = _invoke(
        "5",
        thread="fallback-pending",
        state={"pending_clarification": {"kind": "details", "question": "How many days?"}},
    )

    assert result["workflow_type"] == "plan"
    assert result["requires_user_input"] is True


def test_model_rag_intent_is_overridden_for_a_pending_interest_answer():
    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator.agent import OrchestratorDecision

    decision = OrchestratorDecision(
        intent="rag",
        trip_updates=TripRequirements(),
        knowledge_question="أماكن سياحية",
    )
    state = {
        "trip_requirements": {
            "destination": "Luxor",
            "duration_days": 3,
            "traveler_count": 2,
            "nationality": "egyptian",
            "budget_amount": 3000,
            "budget_currency": "EGP",
        },
        "missing_information": ["interests"],
    }

    intent, updates, question = _normalize_decision(decision, "أماكن سياحية", state)

    assert intent == "plan"
    assert question is None
    assert updates["interests"] == []


def test_model_rag_intent_is_kept_for_a_real_question_while_a_detail_is_pending():
    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator.agent import OrchestratorDecision

    decision = OrchestratorDecision(
        intent="rag",
        trip_updates=TripRequirements(),
        knowledge_question="هل أحتاج فيزا لمصر؟",
    )
    state = {
        "trip_requirements": {"destination": "Luxor"},
        "missing_information": ["interests"],
    }

    intent, _, question = _normalize_decision(
        decision, "هل أحتاج فيزا لمصر؟", state
    )

    assert intent == "rag"
    assert question == "هل أحتاج فيزا لمصر؟"


def test_multi_city_message_beats_the_model_single_city():
    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator.agent import OrchestratorDecision

    # The model tends to keep one city; the user named two.
    decision = OrchestratorDecision(
        intent="plan",
        trip_updates=TripRequirements(destination="Luxor", duration_days=2),
    )

    intent, updates, _ = _normalize_decision(
        decision,
        "عاوز خطة يومين في الأقصر وأسوان",
        {"trip_requirements": {}},
    )

    assert intent == "plan"
    assert updates["destination"] == "Luxor, Aswan"
    assert updates["duration_days"] == 2


def test_country_scope_beats_the_model_single_city():
    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator.agent import OrchestratorDecision

    decision = OrchestratorDecision(
        intent="plan",
        trip_updates=TripRequirements(destination="Cairo", duration_days=7),
    )

    intent, updates, _ = _normalize_decision(
        decision,
        "عاوز اسبوع في مصر كلها",
        {"trip_requirements": {}},
    )

    assert intent == "plan"
    assert updates["destination"] == "Egypt"
    assert updates["duration_days"] == 7


def test_route_turn_sends_a_generic_interest_answer_to_the_planner():
    from unittest.mock import patch

    from agent.agents.collector.agent import TripRequirements
    from agent.agents.orchestrator import agent as orchestrator_module
    from agent.agents.orchestrator.agent import OrchestratorDecision

    # The model labels the short answer as a knowledge question; routing must
    # still continue the pending trip instead of returning a guide excerpt.
    decision = OrchestratorDecision(
        intent="rag",
        trip_updates=TripRequirements(),
        knowledge_question="أماكن سياحية",
    )
    state = {
        "messages": [{"role": "user", "content": "أماكن سياحية"}],
        "trip_requirements": {
            "destination": "Luxor",
            "duration_days": 3,
            "traveler_count": 2,
            "nationality": "egyptian",
            "budget_amount": 3000,
            "budget_currency": "EGP",
        },
        "missing_information": ["interests"],
        "response": "ما الذي تهتم برؤيته أو القيام به؟",
        "response_language": "ar",
    }

    with patch.object(orchestrator_module, "ask", return_value=decision):
        result = orchestrator_module._route_turn(state, object())

    assert result["workflow_type"] == "plan"
    assert result["trip_updates"]["interests"] == []
    assert result["knowledge_question"] is None


def _choice_pending():
    return {
        "kind": "choice",
        "target": "must_visit_places",
        "question": "Which museum?",
        "requests": [
            {
                "requested_name": "museum",
                "options": ["Egyptian Museum", "National Museum"],
            }
        ],
    }


def test_pending_choice_option_still_resolves_during_outage():
    result = _invoke(
        "Egyptian Museum",
        thread="fallback-choice",
        state={"pending_clarification": _choice_pending()},
    )

    assert result["workflow_type"] == "plan"
    assert result["trip_requirements"]["must_visit_places"] == ["Egyptian Museum"]


def test_knowledge_question_mentioning_option_is_not_a_clarification_answer():
    result = _invoke(
        "What is the history of the Egyptian Museum?",
        thread="fallback-choice-question",
        state={"pending_clarification": _choice_pending()},
    )

    assert result["workflow_type"] == "rag"
    assert result["knowledge_answer"] == t("en", "rag_failed")
    assert result["clarification_prompt"] is None


def test_provider_exception_recommendation_stays_rag():
    result = _invoke(
        "رشحلي أهم الأماكن السياحية في القاهرة.",
        client=_ExplodingClient(),
        thread="fallback-exploding",
    )

    assert result["workflow_type"] == "rag"
    # With retrieval available, an LLM outage yields labelled excerpts from
    # verified sources instead of a generic failure message.
    assert result["knowledge_answer"].startswith(t("ar", "rag_extract_intro"))
    assert result["rag_citations"]
    assert result["clarification_prompt"] is None
    assert result["requires_user_input"] is False


def test_edit_phrase_drops_the_plan_suffix():
    # "ضيف المتحف المصري للخطة" must name the place only; leaving "للخطة"
    # made the revision look for a place literally called "... للخطة".
    assert _edit_phrase("ضيف المتحف المصري للخطة", ("ضيف",)) == "المتحف المصري"
    # _fallback_text normalizes ة to ه, which is what downstream matching uses.
    assert _edit_phrase("احذف برج القاهرة من الخطة", ("احذف",)) == "برج القاهره"
