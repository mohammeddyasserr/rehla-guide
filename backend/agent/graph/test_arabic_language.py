"""Arabic replies for Arabic users; English behavior unchanged.

Runs the real graph (faked LLM, database, geocoding, and solver via the
`PlanGraphTestCase` fixture) plus focused unit checks of each agent's
user-facing messages.
"""

import json
import re
import unittest
from unittest.mock import patch

from agent.graph.test_combined_turns import _stub_missing_heavy_modules

_stub_missing_heavy_modules()

from fastapi import FastAPI  # noqa: E402
from starlette.requests import Request  # noqa: E402

from agent.agents.budget import agent as budget_module  # noqa: E402
from agent.agents.collector import agent as collector_module  # noqa: E402
from agent.agents.collector.agent import TripRequirements, create_collector_agent  # noqa: E402
from agent.agents.places import agent as places_module  # noqa: E402
from agent.agents.orchestrator.agent import OrchestratorDecision  # noqa: E402
from agent.agents.scheduler.agent import scheduler_agent  # noqa: E402
from agent.agents.validation import agent as validation_module  # noqa: E402
from agent.agents.validation.test_agent import _valid_state  # noqa: E402
from agent.graph.test_plan_revision import (  # noqa: E402
    INITIAL_REQUIREMENTS,
    PLAN_TEXT,
    PlanGraphTestCase,
    _decision,
)
from agent.i18n import (  # noqa: E402
    MESSAGES,
    detect_language,
    llm_language_instruction,
    resolve_language,
    t,
)

AR_INSTRUCTION = llm_language_instruction("ar")
EN_INSTRUCTION = llm_language_instruction("en")
_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")


class ArabicAssertions:
    def assert_arabic(self, text, allowed=()):
        """Arabic text whose only Latin content is the given factual values."""
        self.assertTrue(text and _ARABIC.search(text), text)
        rest = text
        for value in allowed:
            rest = rest.replace(value, "")
        self.assertIsNone(_LATIN.search(rest), f"untranslated English in: {text!r}")


class LanguageDetectionTests(unittest.TestCase):
    def test_detects_arabic_english_and_unknown(self):
        self.assertEqual(detect_language("أريد السفر إلى القاهرة"), "ar")
        self.assertEqual(detect_language("أريد زيارة Cairo Tower"), "ar")
        self.assertEqual(detect_language("I want to travel to Cairo"), "en")
        for unknown in ("", "5", "👍", "2027-03-10", "٥"):
            self.assertIsNone(detect_language(unknown), unknown)

    def test_resolution_keeps_conversation_language_for_short_replies(self):
        self.assertEqual(resolve_language("نعم", "en"), "ar")
        self.assertEqual(resolve_language("5", "ar"), "ar")
        self.assertEqual(resolve_language("hello", "ar"), "en")
        # 6. Unknown language with no history falls back to English.
        self.assertEqual(resolve_language("5", None), "en")
        self.assertEqual(resolve_language("👍", "xx"), "en")

    def test_every_english_message_has_an_arabic_translation(self):
        self.assertEqual(set(MESSAGES["en"]) - set(MESSAGES["ar"]), set())

    def test_english_texts_match_previous_hardcoded_strings(self):
        self.assertEqual(t("en", "ask.start_date"), "When will your trip start?")
        self.assertEqual(
            t("en", "correct_details", errors="traveler_count must be at least 1"),
            "Please correct these trip details: traveler_count must be at least 1.",
        )
        self.assertEqual(
            t("en", "schedule_failed", error="boom"), "I couldn't create the schedule: boom"
        )
        self.assertEqual(
            t("en", "revision_failed", reason="X"),
            "I couldn't apply that change. X\n\nYour current plan has not been changed.",
        )


class ArabicConversationTests(ArabicAssertions, PlanGraphTestCase):
    """The fixture's first turn is Arabic, so the conversation is Arabic."""

    initial_message = "خطط لرحلتي إلى القاهرة"

    def new_thread(self, name):
        self.config = {"configurable": {"thread_id": name}}

    # 3. Final plan wording is instructed to use Arabic.
    def test_final_plan_wording_is_instructed_in_arabic(self):
        self.assertEqual(self.first_turn["response_language"], "ar")
        self.assertIn(AR_INSTRUCTION, self.plan_prompts[-1])
        self.assertEqual(self.first_turn["response"], PLAN_TEXT)

    # 1. Missing-field questions in Arabic.
    def test_missing_fields_get_arabic_clarification(self):
        self.new_thread("ar-missing")
        result = self.send("أريد السفر إلى القاهرة", _decision(destination="Cairo"))

        self.assertEqual(result["response_language"], "ar")
        self.assertIn(t("ar", "ask.duration_days"), result["response"])
        self.assertIn(t("ar", "ask.traveler_count"), result["response"])
        self.assertNotIn(t("ar", "ask.start_date"), result["response"])
        self.assert_arabic(result["response"])
        self.assertTrue(result["requires_user_input"])

    # 4. Short follow-ups keep Arabic.
    def test_short_follow_up_keeps_arabic(self):
        self.new_thread("ar-follow-up")
        self.send("أريد السفر إلى القاهرة", _decision(destination="Cairo"))
        result = self.send("5", _decision(duration_days=5))
        self.assertEqual(result["response_language"], "ar")
        self.assert_arabic(result["response"])
        self.assertIn(t("ar", "ask.traveler_count"), result["response"])

    def test_switching_to_english_replies_in_english(self):
        self.new_thread("ar-then-en")
        self.send("أريد السفر إلى القاهرة", _decision(destination="Cairo"))
        result = self.send("For 3 days please", _decision(duration_days=3))
        self.assertEqual(result["response_language"], "en")
        self.assertIn("How many people are traveling?", result["response"])

    # 2. Place-selection messages in Arabic (names kept as data).
    def test_unmatched_place_asks_in_arabic(self):
        self.new_thread("ar-place")
        requirements = {**INITIAL_REQUIREMENTS, "must_visit_places": ["Zzzz"]}
        result = self.send("أريد زيارة Zzzz", _decision(**requirements))
        self.assertEqual(
            result["response"], "لم أجد مكانًا يطابق 'Zzzz'. هل يمكنك توضيح اسم المكان؟"
        )

    def test_ambiguous_place_offers_choices_in_arabic(self):
        self.new_thread("ar-place-choices")
        requirements = {**INITIAL_REQUIREMENTS, "must_visit_places": ["Museum"]}
        result = self.send("أريد زيارة المتحف", _decision(**requirements))
        self.assert_arabic(result["response"], allowed=("Museum", "Egyptian", "Coptic"))
        self.assertIn("ماذا تقصد بـ 'Museum'", result["response"])

    def test_no_places_for_interests_in_arabic(self):
        self.new_thread("ar-no-places")
        requirements = {**INITIAL_REQUIREMENTS, "must_visit_places": [], "interests": ["beaches"]}
        # The city itself has no places, so the sightseeing fallback cannot
        # help; the localized last-resort message must still be Arabic.
        with patch.object(
            places_module, "get_places", side_effect=lambda city=None: []
        ), patch.object(
            places_module, "search_places", side_effect=lambda city, category: []
        ):
            result = self.send("أحب الشواطئ", _decision(**requirements))
        self.assertIn("لم أجد أماكن في Cairo تطابق beaches", result["response"])
        self.assert_arabic(result["response"], allowed=("Cairo", "beaches"))

    # 2. Budget decision in Arabic, with factual values unchanged.
    def test_budget_decision_in_arabic_keeps_values(self):
        result = self.send("اجعل الميزانية 50 جنيه", _decision(budget_amount=50))
        self.assertIn("- Egyptian Museum: 100 EGP", result["response"])
        self.assertIn("إلى 100 EGP", result["response"])
        self.assertTrue(result["response"].endswith("لم يتم تغيير خطتك الحالية."))
        self.assert_arabic(result["response"], allowed=("Egyptian Museum", "EGP"))

    # 2. Scheduler/validation failure during a revision, in Arabic.
    def test_failed_revision_message_in_arabic(self):
        self.solve = lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("OSRM down"))
        result = self.send("انقل الرحلة إلى 2027-04-01", _decision(start_date="2027-04-01"))
        self.assertTrue(result["response"].startswith("تعذّر تطبيق هذا التغيير."))
        self.assert_arabic(result["response"])  # no English diagnostics leak
        self.assertEqual(result["trip_plan"], self.first_turn["trip_plan"])

    def test_successful_revision_summary_in_arabic(self):
        result = self.send("انقل الرحلة إلى 2027-04-01", _decision(start_date="2027-04-01"))
        self.assertTrue(result["response"].startswith("حدّثتُ خطتك. تم تغيير تاريخ البدء إلى 2027-04-01."))
        self.assertIn(AR_INSTRUCTION, self.plan_prompts[-1])

    def test_ambiguous_revision_asks_in_arabic(self):
        result = self.send("احذف المتحف", _decision(remove=["museum"]))
        self.assertEqual(
            result["response"], "أي مكان تريد أن أحذفه: 'Egyptian Museum' أو 'Coptic Museum'؟"
        )

    # 3. Small talk and RAG are instructed to answer in Arabic.
    def test_small_talk_and_orchestrator_use_arabic(self):
        self.send("شكرا جزيلا", _decision(intent="end"))
        decision_call, reply_call = self.orchestrator_calls[-2:]
        self.assertEqual(json.loads(decision_call["user_message"])["response_language"], "ar")
        self.assertIn(AR_INSTRUCTION, reply_call["system_prompt"])

    def test_rag_is_instructed_in_arabic(self):
        prompts = []

        def rag_ask(**kwargs):
            prompts.append(kwargs["system_prompt"])
            return "سعر تذكرة معبد الكرنك 220 جنيهًا."

        decision = OrchestratorDecision(
            intent="rag",
            trip_updates=TripRequirements(),
            knowledge_question="كم سعر تذكرة معبد الكرنك؟",
        )
        tool_result = {
            "query": "كم سعر تذكرة معبد الكرنك؟",
            "results": [{
                "doc_id": "karnak_001::practical::0",
                "section": "practical",
                "content": (
                    '{"prices": {"currency": "EGP", "tickets": '
                    '[{"name": "Entry", "foreigner_adult": 220}]}}'
                ),
                "metadata": {
                    "place_name": "Karnak Temple",
                    "name_arabic": "معبد الكرنك",
                },
            }],
        }
        with (
            patch("agent.agents.rag.rag.ask", side_effect=rag_ask),
            patch("agent.agents.rag.rag.rag_tool", return_value=tool_result),
        ):
            result = self.send("كم سعر تذكرة معبد الكرنك؟", decision)
        self.assertIn(AR_INSTRUCTION, prompts[0])
        self.assertEqual(result["response"], "سعر تذكرة معبد الكرنك 220 جنيهًا.")


class ArabicAgentMessageTests(ArabicAssertions, unittest.TestCase):
    """2. Direct checks of each agent's fixed messages in Arabic."""

    def test_collector_invalid_values_and_geocode_errors(self):
        collector = create_collector_agent()
        result = collector({"response_language": "ar", "trip_updates": {"traveler_count": 0}})
        self.assertIn("يرجى تصحيح تفاصيل الرحلة التالية: يجب أن يكون عدد المسافرين واحدًا على الأقل.", result["clarification_prompt"])
        self.assert_arabic(result["clarification_prompt"])
        # Diagnostics stay English.
        self.assertIn("traveler_count must be at least 1", result["agent_results"]["collector"]["error"])

        with patch.object(collector_module, "geocode_location", side_effect=ValueError("I couldn't find coordinates for 'Nowhere'.")):
            result = collector({"response_language": "ar", "trip_updates": {"starting_point": "Nowhere"}})
        self.assertEqual(
            result["clarification_prompt"],
            "تعذّر العثور على إحداثيات 'Nowhere'. يرجى تقديم عنوان أو اسم مكان أوضح لنقطة البداية.",
        )

    def test_budget_failure(self):
        state = {
            "response_language": "ar",
            "selected_places": [],
            "trip_requirements": {"budget_amount": 100, "budget_currency": "EGP"},
        }
        with patch.object(budget_module, "get_selected_places", return_value=[]):
            result = budget_module.budget_agent(state)
        self.assert_arabic(result["response"])
        self.assertTrue(result["budget_summary"]["error"].startswith("No places were selected"))

    def test_scheduler_messages(self):
        needs_places = scheduler_agent({"response_language": "ar", "budget_summary": {"included_places": []}})
        self.assertEqual(needs_places["response"], t("ar", "schedule_needs_places"))
        failed_budget = scheduler_agent(
            {"response_language": "ar", "budget_summary": {"status": "failed", "error": "Nationality is required"}}
        )
        self.assertEqual(failed_budget["response"], "خطة الميزانية غير متاحة.")
        no_start = scheduler_agent(
            {"response_language": "ar", "budget_summary": {"included_places": [{"place_id": "p"}]}, "trip_requirements": {}}
        )
        self.assert_arabic(no_start["response"])

    def test_validation_failure_and_fallback_plan(self):
        broken = {**_valid_state(), "response_language": "ar", "trip_plan": {"days": []}}
        broken["agent_results"] = {**broken["agent_results"], "scheduler": {"status": "error"}}
        result = validation_module.validation_agent(broken)
        self.assertEqual(result["response"], t("ar", "validation_failed"))
        self.assertTrue(all(_LATIN.search(error) for error in result["validation_errors"]))

        with patch.object(validation_module, "ask", side_effect=RuntimeError("LLM down")):
            result = validation_module.validation_agent({**_valid_state(), "response_language": "ar"}, groq_client=object())
        self.assertTrue(result["plan_valid"])
        self.assert_arabic(result["response"], allowed=("City Museum", "USD"))
        # The chat summary is short and states the per-person total; the
        # day-by-day detail lives in the plan card, not in the message.
        self.assertIn("إجمالي الفرد: 25 USD (≈ 1200 جنيه مصري)", result["response"])
        self.assertNotIn("Per-person total", result["response"])
        self.assertLessEqual(
            len([line for line in result["response"].splitlines() if line.strip()]),
            6,
        )


class EnglishUnchangedTests(PlanGraphTestCase):
    """5. English conversations keep their English messages."""

    def test_english_plan_and_prompts(self):
        self.assertEqual(self.first_turn["response_language"], "en")
        self.assertIn(EN_INSTRUCTION, self.plan_prompts[-1])

    def test_english_budget_decision_is_the_original_message(self):
        result = self.send("Budget 50 EGP", _decision(budget_amount=50))
        self.assertIn(
            "Your must-visit places exceed your budget by 50.0 EGP:\n- Egyptian Museum: 100 EGP",
            result["response"],
        )
        self.assertIn("Reply 'keep' to accept", result["response"])

    def test_english_missing_fields(self):
        self.config = {"configurable": {"thread_id": "en-missing"}}
        result = self.send("I want to go to Cairo", _decision(destination="Cairo"))
        self.assertEqual(
            result["response"],
            "Got it — Cairo.\n"
            "A few details and I'll build your plan:\n"
            "• How many days will your trip last?\n"
            "• How many people are traveling?",
        )

    # 6. Unknown language on a new conversation falls back to English.
    def test_unknown_language_falls_back_to_english(self):
        self.config = {"configurable": {"thread_id": "unknown"}}
        result = self.send("👍 5", _decision(destination="Cairo"))
        self.assertEqual(result["response_language"], "en")
        self.assertIn("How many days will your trip last?", result["response"])


class ChatApiLanguageTests(unittest.TestCase):
    def test_api_returns_language_and_translated_fallback(self):
        import os

        os.environ.setdefault("DATABASE_URL", "sqlite://")
        from contextlib import contextmanager

        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from models.chat import ChatMessage, ChatThread
        from routes.chats import ChatRequest, send_message

        engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        ChatThread.__table__.create(engine)
        ChatMessage.__table__.create(engine)
        db = sessionmaker(bind=engine, expire_on_commit=False)()
        self.addCleanup(engine.dispose)
        self.addCleanup(db.close)

        class Graph:
            def invoke(self, _input, config):
                return {"response": None, "response_language": "ar", "trip_plan": {"days": []}}

        class Rotator:
            @contextmanager
            def track_usage(self):
                yield []

        app = FastAPI()
        app.state.chat_graph = Graph()
        app.state.groq_client_rotator = Rotator()
        from uuid import uuid4

        from services.auth import AuthenticatedUser

        user = AuthenticatedUser(user_id=uuid4(), claims={"app_metadata": {"role": "user"}})
        response = send_message(ChatRequest(message="نعم"), Request({"type": "http", "app": app}), db, user)
        self.assertEqual(response.response_language, "ar")
        self.assertEqual(response.message, "خطة رحلتك جاهزة.")


if __name__ == "__main__":
    unittest.main()
