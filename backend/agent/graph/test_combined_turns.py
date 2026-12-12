"""Combined trip-details + travel-question turns through the real graph.

LLM calls are faked by patching `ask` in the orchestrator and RAG modules, and
geocoding is patched in the collector, so no network or API keys are needed.
Required fields stay missing in every scenario, so the places, budget,
scheduler, and validation nodes are never reached.
"""

import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = "sqlite://"


def _stub_missing_heavy_modules() -> None:
    """Stub optional heavy dependencies the graph imports but these tests never run."""
    try:
        import agent.tools.rag_tool  # noqa: F401
    except ImportError:
        stub = types.ModuleType("agent.tools.rag_tool")
        stub.rag_tool = lambda **_kwargs: {"results": []}
        sys.modules["agent.tools.rag_tool"] = stub


_stub_missing_heavy_modules()

from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from agent.agents.collector import agent as collector_module  # noqa: E402
from agent.agents.collector.agent import TripRequirements  # noqa: E402
from agent.agents.orchestrator import agent as orchestrator_module  # noqa: E402
from agent.agents.orchestrator.agent import (  # noqa: E402
    OrchestratorDecision,
    _normalize_decision,
)
from agent.agents.rag import rag as rag_module  # noqa: E402
from agent.graph.main_graph import compose_response, create_graph  # noqa: E402
from agent.i18n import t  # noqa: E402


VISA_QUESTION = "Do I need a visa to travel to Egypt?"
VISA_ANSWER = "Visa requirements depend on your nationality."
START_DATE_QUESTION = "When will your trip start?"


def _decision(intent, question=None, **updates):
    return OrchestratorDecision(
        intent=intent,
        trip_updates=TripRequirements(**updates),
        knowledge_question=question,
    )


class FakeLLM:
    """Queue of orchestrator decisions plus a recorder for RAG questions."""

    def __init__(self):
        self.decisions = []
        self.rag_questions = []
        self.call_tools = False
        self.rag_answer = VISA_ANSWER

    def orchestrator_ask(self, **kwargs):
        if kwargs.get("response_model") is OrchestratorDecision:
            return self.decisions.pop(0)
        return "Hello! How can I help with your trip?"

    def rag_ask(self, **kwargs):
        latest = kwargs["user_message"].split("Latest question:\n", 1)[1]
        self.rag_questions.append(latest)
        return self.rag_answer


class CombinedTurnGraphTests(unittest.TestCase):
    def setUp(self):
        self.llm = FakeLLM()
        patchers = [
            patch.object(orchestrator_module, "ask", side_effect=self.llm.orchestrator_ask),
            patch.object(rag_module, "ask", side_effect=self.llm.rag_ask),
            patch.object(
                collector_module,
                "geocode_location",
                side_effect=lambda name, context=None: {"name": name, "lat": 30.0, "lng": 31.0},
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.graph = create_graph(MemorySaver(), groq_client=object(), embedder=None)
        self.config = {"configurable": {"thread_id": "test-thread"}}

    def send(self, text, decision):
        self.llm.decisions.append(decision)
        return self.graph.invoke(
            {"messages": [{"role": "user", "content": text}]},
            config=self.config,
        )

    def test_combined_message_updates_trip_and_answers_question(self):
        message = "I'm traveling to Cairo in March. Also, do I need a visa?"
        result = self.send(message, _decision("plan", VISA_QUESTION, destination="Cairo"))

        # The separated visa question reaches RAG, but the corpus has no visa
        # evidence, so the deterministic "not covered" answer is returned.
        self.assertIn("does not cover visas", result["knowledge_answer"])
        self.assertEqual(result["trip_requirements"]["destination"], "Cairo")
        # G4: only duration and travellers are still required. An ambiguous
        # month is not guessed; the trip starts tomorrow by default.
        self.assertNotIn("start_date", result["missing_information"])
        self.assertTrue(result["trip_requirements"].get("start_date_assumed"))
        self.assertIn("duration_days", result["missing_information"])
        self.assertIn("traveler_count", result["missing_information"])
        self.assertTrue(result["requires_user_input"])

    def test_combined_message_response_contains_answer_and_clarification(self):
        message = "I'm traveling to Cairo in March. Also, do I need a visa?"
        result = self.send(message, _decision("plan", VISA_QUESTION, destination="Cairo"))

        self.assertIn(t("en", "ask.duration_days"), result["clarification_prompt"])
        self.assertIn("does not cover visas", result["response"])
        self.assertIn(result["clarification_prompt"], result["response"])

    def test_trip_only_message_skips_rag(self):
        result = self.send(
            "Plan 5 days in Luxor",
            _decision("plan", destination="Luxor", duration_days=5),
        )

        self.assertEqual(self.llm.rag_questions, [])
        self.assertIsNone(result["knowledge_answer"])
        self.assertEqual(result["trip_requirements"]["duration_days"], 5)
        self.assertNotIn("duration_days", result["missing_information"])
        self.assertEqual(result["response"], result["clarification_prompt"])
        self.assertTrue(result["requires_user_input"])

    def test_knowledge_only_question_while_trip_pending_goes_to_rag(self):
        first = self.send("I want to visit Aswan", _decision("plan", destination="Aswan"))
        self.assertTrue(first["requires_user_input"])

        second = self.send("Do I need a visa?", _decision("rag", VISA_QUESTION))

        self.assertIn("does not cover visas", second["response"])
        # The collector would re-ask for the missing fields; it must not run.
        self.assertIsNone(second["clarification_prompt"])
        self.assertEqual(second["trip_requirements"], first["trip_requirements"])

    def test_pending_requirements_survive_rag_answer(self):
        first = self.send(
            "Aswan please",
            _decision("plan", destination="Aswan"),
        )
        self.send("Do I need a visa?", _decision("rag", VISA_QUESTION))

        saved = self.graph.get_state(self.config).values
        self.assertEqual(saved["trip_requirements"], first["trip_requirements"])
        self.assertEqual(saved["missing_information"], first["missing_information"])

        # The next trip answer continues from the preserved requirements.
        third = self.send("2 travelers", _decision("plan", traveler_count=2))
        self.assertEqual(third["trip_requirements"]["destination"], "Aswan")
        self.assertEqual(third["trip_requirements"]["traveler_count"], 2)
        self.assertIsNone(third["knowledge_answer"])

    def test_ambiguous_month_is_not_guessed_as_start_date(self):
        # Even if the model returns a non-exact value, the collector drops it
        # and uses the safe tomorrow default instead of inventing a month.
        for value in ("March", "2027-03", "2027-02-30"):
            with self.subTest(value=value):
                self.config = {"configurable": {"thread_id": f"ambiguous-{value}"}}
                result = self.send(
                    "I'm traveling to Cairo in March",
                    _decision("plan", destination="Cairo", start_date=value),
                )
                self.assertNotEqual(result["trip_requirements"].get("start_date"), value)
                self.assertTrue(result["trip_requirements"].get("start_date_assumed"))
                self.assertNotIn("start_date", result["missing_information"])
                self.assertNotIn(START_DATE_QUESTION, result["response"])
                self.assertIn(t("en", "ask.duration_days"), result["response"])

    def test_exact_start_date_is_kept(self):
        result = self.send(
            "Cairo starting 2027-03-14",
            _decision("plan", destination="Cairo", start_date="2027-03-14"),
        )
        self.assertEqual(result["trip_requirements"]["start_date"], "2027-03-14")
        self.assertNotIn("start_date", result["missing_information"])

    def test_greeting_returns_small_talk_and_keeps_trip(self):
        first = self.send("Cairo please", _decision("plan", destination="Cairo"))
        result = self.send("thanks!", _decision("end"))

        self.assertEqual(result["response"], "Hello! How can I help with your trip?")
        self.assertEqual(self.llm.rag_questions, [])
        self.assertEqual(result["trip_requirements"], first["trip_requirements"])

    def test_arabic_recommendation_returns_rag_answer_with_citations(self):
        # Target lifecycle: Arabic recommendation -> RAG -> retrieval -> answer
        # -> citations, with no collector questionnaire even though the router
        # may also extract a destination.
        self.llm.call_tools = True
        self.llm.rag_answer = "أهرامات الجيزة من أشهر المعالم السياحية في القاهرة."
        retrieval = {
            "query": "أهم الأماكن السياحية في القاهرة",
            "documents": ["أهرامات الجيزة من أشهر المعالم السياحية في القاهرة."],
            "results": [
                {
                    "doc_id": "cairo_giza_ar",
                    "content": "أهرامات الجيزة من أشهر المعالم السياحية في القاهرة.",
                    "collection": "history",
                    "section": "history",
                    "score": 0.91,
                    "source_type": "dense_retrieval",
                    "source": {"source_file": "audit_cairo_ar.md", "language": "ar"},
                }
            ],
            "methods_used": ["dense", "sparse"],
        }
        patcher = patch.object(rag_module, "rag_tool", return_value=retrieval)
        patcher.start()
        self.addCleanup(patcher.stop)

        result = self.send(
            "رشحلي أهم الأماكن السياحية في القاهرة.",
            _decision(
                "rag",
                "What are the top tourist attractions in Cairo?",
                destination="Cairo",
            ),
        )

        self.assertEqual(self.llm.rag_questions, ["What are the top tourist attractions in Cairo?"])
        self.assertEqual(
            result["knowledge_answer"],
            "أهرامات الجيزة من أشهر المعالم السياحية في القاهرة.",
        )
        self.assertEqual(result["response_language"], "ar")
        self.assertIsNone(result["clarification_prompt"])
        self.assertFalse(result["requires_user_input"])
        self.assertEqual(len(result["rag_citations"]), 1)
        citation = result["rag_citations"][0]
        self.assertEqual(citation["doc_id"], "cairo_giza_ar")
        self.assertEqual(citation["query"], "أهم الأماكن السياحية في القاهرة")
        self.assertEqual(citation["source"]["language"], "ar")
        # Destination extracted by the router must not force an itinerary plan.
        self.assertEqual(result["workflow_type"], "rag")


class PlanContextRecommendationTests(unittest.TestCase):
    """A recommendation must not inherit a planning clarification."""

    ARABIC_QUERY = "أشهر المعالم السياحية التي يمكن زيارتها في القاهرة"
    PLAN_QUESTION = (
        "هل تريد إضافة هذه المعالم إلى خطتك الحالية لمدة 7 أيام "
        "في القاهرة والأقصر وأسوان؟"
    )

    def setUp(self):
        self.llm = FakeLLM()
        self.llm.call_tools = True
        patchers = [
            patch.object(orchestrator_module, "ask", side_effect=self.llm.orchestrator_ask),
            patch.object(rag_module, "ask", side_effect=self.llm.rag_ask),
            patch.object(
                rag_module,
                "rag_tool",
                return_value={
                    "query": "Cairo attractions",
                    "documents": ["The Egyptian Museum is in Cairo."],
                    "results": [
                        {
                            "doc_id": "cairo_1",
                            "content": "The Egyptian Museum is in Cairo.",
                            "collection": "places",
                            "section": "history",
                            "score": 0.9,
                            "source_type": "dense_retrieval",
                            "source": {"source_file": "cairo.md"},
                        }
                    ],
                    "methods_used": ["dense", "sparse"],
                },
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.graph = create_graph(MemorySaver(), groq_client=object(), embedder=None)
        self.config = {"configurable": {"thread_id": "plan-context"}}
        self.prior_plan = {
            "trip_requirements": {
                "destination": "Egypt",
                "duration_days": 7,
                "start_date": "2027-03-15",
                "traveler_count": 2,
                "nationality": "egyptian",
                "budget_amount": 8000,
                "budget_currency": "EGP",
                "interests": ["history"],
            },
            "trip_plan": {"days": [{"day": 1, "places": ["Egyptian Museum"]}]},
            "plan_valid": True,
            "budget_summary": {
                "included_places": [
                    {"place_id": "1", "place_name": "Egyptian Museum"}
                ]
            },
        }

    def test_recommendation_with_existing_plan_stays_rag_only(self):
        self.llm.rag_answer = "المتحف المصري في القاهرة."
        self.llm.decisions.append(
            OrchestratorDecision(
                intent="plan",
                trip_updates=TripRequirements(),
                knowledge_question=self.ARABIC_QUERY,
                clarification_question=self.PLAN_QUESTION,
            )
        )

        result = self.graph.invoke(
            {
                "messages": [{"role": "user", "content": self.ARABIC_QUERY}],
                **self.prior_plan,
            },
            config=self.config,
        )

        self.assertEqual(result["workflow_type"], "rag")
        self.assertIsNone(result["clarification_prompt"])
        self.assertFalse(result["requires_user_input"])
        self.assertEqual(result["response"], "المتحف المصري في القاهرة.")
        self.assertEqual(self.llm.rag_questions, [self.ARABIC_QUERY])

    def test_genuine_plan_change_keeps_its_clarification(self):
        message = "Make my plan cheaper, and what is the weather in Cairo?"
        self.llm.decisions.append(
            OrchestratorDecision(
                intent="plan",
                trip_updates=TripRequirements(),
                knowledge_question="What is the weather in Cairo?",
                clarification_question="How much cheaper?",
            )
        )

        result = self.graph.invoke(
            {"messages": [{"role": "user", "content": message}], **self.prior_plan},
            config=self.config,
        )

        self.assertEqual(result["workflow_type"], "revise")
        self.assertEqual(result["clarification_prompt"], "How much cheaper?")
        self.assertIn("does not cover weather", result["response"])
        self.assertIn("How much cheaper?", result["response"])


class ComposeResponseTests(unittest.TestCase):
    def test_orders_and_joins_parts(self):
        state = {
            "knowledge_answer": " Answer. ",
            "clarification_prompt": "Question?",
            "response": None,
        }
        self.assertEqual(compose_response(state), {"response": "Answer.\n\nQuestion?"})

    def test_keeps_stage_response_and_drops_duplicates(self):
        state = {"knowledge_answer": "Same", "clarification_prompt": None, "response": "Same"}
        self.assertEqual(compose_response(state), {"response": "Same"})

    def test_empty_turn(self):
        self.assertEqual(compose_response({}), {"response": None})


class NormalizeDecisionTests(unittest.TestCase):
    def test_planning_updates_force_plan_intent(self):
        intent, updates, question = _normalize_decision(
            _decision("rag", VISA_QUESTION, destination="Cairo", duration_days=3), "msg"
        )
        self.assertEqual(
            (intent, updates, question),
            ("plan", {"destination": "Cairo", "duration_days": 3}, VISA_QUESTION),
        )

    def test_destination_only_recommendation_stays_rag(self):
        # "recommend places in Cairo" may extract a destination, but that must
        # not turn a knowledge question into an itinerary questionnaire.
        intent, updates, question = _normalize_decision(
            _decision("rag", VISA_QUESTION, destination="Cairo"), "msg"
        )
        self.assertEqual((intent, updates, question), ("rag", {"destination": "Cairo"}, VISA_QUESTION))

    def test_rag_without_question_uses_latest_message(self):
        self.assertEqual(
            _normalize_decision(_decision("rag"), "Is Luxor safe?"),
            ("rag", {}, "Is Luxor safe?"),
        )

    def test_failure_uses_deterministic_fallback(self):
        # When the LLM is unavailable, a recommendation stays on the RAG path
        # instead of becoming a trip-planning questionnaire.
        self.assertEqual(
            _normalize_decision(None, "Recommend the best places in Cairo."),
            ("rag", {}, "Recommend the best places in Cairo."),
        )
        self.assertEqual(
            _normalize_decision(None, "Plan a 3-day trip to Cairo.")[0],
            "plan",
        )

    def test_no_client_skips_llm(self):
        self.assertIsNone(orchestrator_module._interpret({"messages": []}, None))


if __name__ == "__main__":
    unittest.main()
