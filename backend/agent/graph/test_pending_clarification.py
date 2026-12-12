"""Short answers to pending planning clarifications must not be sent to RAG.

The fake orchestrator LLM deliberately reproduces the real misclassification
(intent 'rag' with the fragment as the knowledge question) to prove that the
routing relies on the stored pending clarification, not on the LLM's label.
"""

import json
import unittest
from unittest.mock import patch

from agent.graph.test_combined_turns import _stub_missing_heavy_modules

_stub_missing_heavy_modules()

from agent.agents.collector.agent import TripRequirements  # noqa: E402
from agent.agents.orchestrator.agent import ItineraryEdits, OrchestratorDecision  # noqa: E402
from agent.graph.test_plan_revision import (  # noqa: E402
    CATALOG,
    INITIAL_REQUIREMENTS,
    PLAN_TEXT,
    PlanGraphTestCase,
    _decision,
)

NMEC = "National Museum of Egyptian Civilization"
QUESTION = f"What do you mean by 'Egyptian museum'? Did you mean 'Coptic Museum', or '{NMEC}'?"


def _misread_as_rag(question, answer=None, **updates):
    """What the LLM returned in the bug: a standalone RAG question."""
    return OrchestratorDecision(
        intent="rag",
        trip_updates=TripRequirements(**updates),
        knowledge_question=question,
        clarification_answer=answer,
    )


class PendingClarificationTests(PlanGraphTestCase):
    def setUp(self):
        CATALOG["nmec"] = {"id": "nmec", "name": NMEC, "cost": 60}
        self.addCleanup(CATALOG.pop, "nmec", None)
        super().setUp()
        self.rag_questions = []
        rag_patch = patch("agent.agents.rag.rag.ask", side_effect=self.rag_ask)
        rag_patch.start()
        self.addCleanup(rag_patch.stop)
        retrieval = {
            "query": "q",
            "documents": ["The NMEC opened in 2021."],
            "results": [
                {
                    "doc_id": "doc-1",
                    "content": "The NMEC opened in 2021.",
                    "collection": "places",
                    "section": "history",
                    "score": 0.9,
                    "source_type": "dense_retrieval",
                    "source": {"source_file": "nmec.md"},
                }
            ],
            "methods_used": ["dense"],
        }
        rag_tool_patch = patch(
            "agent.agents.rag.rag.rag_tool", return_value=retrieval
        )
        rag_tool_patch.start()
        self.addCleanup(rag_tool_patch.stop)
        # A new trip whose must-visit place needs a choice between two museums.
        self.config = {"configurable": {"thread_id": "pending"}}
        requirements = {**INITIAL_REQUIREMENTS, "must_visit_places": ["Egyptian museum"]}
        with patch(
            "agent.agents.places.agent.match_place_name",
            return_value={
                "status": "requires_user_input",
                "candidates": [CATALOG["museum-cop"], CATALOG["nmec"]],
            },
        ):
            self.asked = self.send("Plan Cairo; I want the Egyptian museum", _decision(**requirements))

    def rag_ask(self, **kwargs):
        latest = kwargs["user_message"].split("Latest question:\n", 1)[1]
        self.rag_questions.append(latest)
        return "It opened in 2021."

    def test_question_is_recorded_as_pending(self):
        self.assertEqual(self.asked["response"], QUESTION)
        pending = self.asked["pending_clarification"]
        self.assertEqual(pending["kind"], "choice")
        self.assertEqual(pending["requests"][0]["options"], ["Coptic Museum", NMEC])

    def test_fragment_answer_continues_planning_not_rag(self):
        result = self.send("Egyptian Civilization", _misread_as_rag("Egyptian Civilization"))

        self.assertEqual(self.rag_questions, [])
        self.assertIn(NMEC, result["trip_requirements"]["must_visit_places"])
        self.assertTrue(result["plan_valid"], result.get("validation_errors"))
        self.assertIn("nmec", {stop["place_id"] for day in result["trip_plan"]["days"] for stop in day["stops"]})
        self.assertEqual(result["response"], PLAN_TEXT)
        self.assertIsNone(result["pending_clarification"])

    def test_llm_receives_pending_clarification_context(self):
        self.send("Egyptian Civilization", _misread_as_rag("Egyptian Civilization"))
        context = json.loads(self.orchestrator_calls[-1]["user_message"])
        self.assertEqual(context["pending_clarification"]["question"], QUESTION)
        self.assertEqual(context["pending_clarification"]["options"], ["Coptic Museum", NMEC])
        # The assistant's question is now part of the recent conversation too.
        self.assertIn(
            {"role": "assistant", "content": QUESTION},
            context["recent_messages"],
        )

    def test_option_number_selects_choice(self):
        result = self.send("2", _misread_as_rag("2"))
        self.assertEqual(self.rag_questions, [])
        self.assertIn(NMEC, result["trip_requirements"]["must_visit_places"])

    def test_combined_answer_and_question_sends_only_question_to_rag(self):
        question = f"When did the {NMEC} open?"
        result = self.send(
            "Egyptian Civilization. Also, when did it open?",
            _misread_as_rag(question, answer="Egyptian Civilization"),
        )

        self.assertEqual(self.rag_questions, [question])
        self.assertIn(NMEC, result["trip_requirements"]["must_visit_places"])
        self.assertTrue(result["plan_valid"])
        self.assertTrue(result["response"].startswith("It opened in 2021.\n\n"))

    def test_ambiguous_answer_asks_focused_clarification(self):
        result = self.send("the museum", _misread_as_rag("the museum", answer="museum"))

        self.assertEqual(self.rag_questions, [])
        self.assertEqual(result["response"], f"Which one do you mean: 'Coptic Museum', or '{NMEC}'?")
        self.assertTrue(result["requires_user_input"])
        # Still waiting for the same choice; nothing else changed.
        self.assertEqual(result["pending_clarification"], self.asked["pending_clarification"])
        self.assertEqual(result["trip_requirements"], self.asked["trip_requirements"])

    def test_unmatched_answer_repeats_the_pending_question(self):
        result = self.send("the big one", _misread_as_rag("the big one", answer="the big one"))
        self.assertEqual(self.rag_questions, [])
        self.assertEqual(result["response"], QUESTION)
        self.assertEqual(result["pending_clarification"], self.asked["pending_clarification"])

    def test_independent_factual_question_still_goes_to_rag(self):
        question = "Do I need a visa to visit Egypt?"
        result = self.send(question, _misread_as_rag(question))

        # A visa question is routed to RAG, but the knowledge base has no visa
        # evidence, so the deterministic gap answer is returned without asking
        # the model to reason around missing sources.
        self.assertEqual(self.rag_questions, [])
        self.assertEqual(result["agent_results"]["rag"]["status"], "gap")
        self.assertIn("does not cover visas", result["response"])
        # The planning question stays pending for the next turn.
        self.assertEqual(result["pending_clarification"], self.asked["pending_clarification"])
        follow_up = self.send("Egyptian Civilization", _misread_as_rag("Egyptian Civilization"))
        self.assertIn(NMEC, follow_up["trip_requirements"]["must_visit_places"])

    def test_question_mentioning_an_option_is_not_treated_as_answer(self):
        question = "What is the history of the Coptic Museum?"
        self.send(question, _misread_as_rag(question))
        self.assertEqual(self.rag_questions, [question])


class PendingDetailsTests(PlanGraphTestCase):
    """Missing-field and revision questions are also protected."""

    def test_answer_to_missing_field_question_is_not_rag(self):
        self.config = {"configurable": {"thread_id": "details"}}
        self.send("Cairo please", _decision(destination="Cairo"))
        # The LLM labels the answer as rag but also says it answers the question.
        decision = _misread_as_rag("Tahrir Square", answer="Tahrir Square", starting_point="Tahrir Square")
        with patch("agent.agents.rag.rag.ask") as rag_ask:
            result = self.send("Tahrir Square", decision)
        rag_ask.assert_not_called()
        self.assertEqual(result["trip_requirements"]["starting_point"]["name"], "Tahrir Square")

    def test_revision_choice_answer_removes_the_chosen_place(self):
        asked = self.send("Remove the museum", _decision(remove=["museum"]))
        self.assertEqual(asked["pending_clarification"]["target"], "remove_places")

        with patch("agent.agents.rag.rag.ask") as rag_ask:
            result = self.send("Coptic", _misread_as_rag("Coptic"))
        rag_ask.assert_not_called()
        self.assertTrue(result["plan_valid"])
        self.assertIn("museum-cop", result["trip_requirements"]["excluded_place_ids"])
        self.assertNotIn(
            "museum-cop",
            {stop["place_id"] for day in result["trip_plan"]["days"] for stop in day["stops"]},
        )


if __name__ == "__main__":
    unittest.main()
