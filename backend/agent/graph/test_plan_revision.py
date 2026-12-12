"""Revising an already generated trip plan through the real graph.

The LLM, database, geocoding, and route solver are faked; place selection,
budget optimization (knapsack), routing between stages, the revision logic,
and validation all run for real.
"""

import copy
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from agent.graph.test_combined_turns import _stub_missing_heavy_modules

_stub_missing_heavy_modules()

from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from agent.agents.budget import agent as budget_module  # noqa: E402
from agent.agents.collector import agent as collector_module  # noqa: E402
from agent.agents.collector.agent import TripRequirements  # noqa: E402
from agent.agents.orchestrator import agent as orchestrator_module  # noqa: E402
from agent.agents.orchestrator.agent import ItineraryEdits, OrchestratorDecision  # noqa: E402
from agent.agents.places import agent as places_module  # noqa: E402
from agent.agents.scheduler import agent as scheduler_module  # noqa: E402
from agent.agents.scheduler.agent import DayPlan, Schedule, Stop  # noqa: E402
from agent.agents.validation import agent as validation_module  # noqa: E402
from agent.graph.main_graph import create_graph  # noqa: E402


CATALOG = {
    "museum-egy": {"id": "museum-egy", "name": "Egyptian Museum", "cost": 100},
    "tower": {"id": "tower", "name": "Cairo Tower", "cost": 50},
    "khan": {"id": "khan", "name": "Khan el-Khalili", "cost": 30},
    "museum-cop": {"id": "museum-cop", "name": "Coptic Museum", "cost": 40},
}
INTEREST_RESULTS = {"views": ["tower"], "markets": ["khan"], "history": ["museum-cop"]}

INITIAL_REQUIREMENTS = dict(
    destination="Cairo",
    start_date="2027-03-10",
    duration_days=2,
    traveler_count=1,
    children_count=0,
    nationality="egyptian",
    budget_amount=300,
    budget_currency="EGP",
    starting_point="Tahrir Square",
    interests=["views", "markets", "history"],
    must_visit_places=["Egyptian Museum"],
)

PLAN_TEXT = (
    "Day 1: the plan starts at 09:00 and includes the Egyptian Museum. "
    "Per-person total: 180 EGP. Group total: 180 EGP. "
    "Not included: hotels, food, and inter-city transport."
)


def _decision(intent="plan", add=None, remove=None, clarification=None, **updates):
    return OrchestratorDecision(
        intent=intent,
        trip_updates=TripRequirements(**updates),
        itinerary_edits=ItineraryEdits(add_places=add, remove_places=remove),
        clarification_question=clarification,
    )


def _fake_schedule(hotel, selected_places, num_days, start_date, **_kwargs):
    """Deterministic stand-in for the OR-Tools solver: round-robin over days."""
    days = [
        DayPlan(day=index + 1, date=(start_date + timedelta(days=index)).isoformat())
        for index in range(num_days)
    ]
    for position, place in enumerate(selected_places):
        day = days[position % num_days]
        arrive = 9 * 60 + len(day.stops) * 120
        day.stops.append(
            Stop(
                place_id=str(place["id"]),
                name=CATALOG[str(place["id"])]["name"],
                arrive=f"{arrive // 60:02d}:{arrive % 60:02d}",
                leave=f"{(arrive + 90) // 60:02d}:{(arrive + 90) % 60:02d}",
                travel_from_prev_min=30,
            )
        )
    for day in days:
        if day.stops:
            last = day.stops[-1].leave
            minutes = int(last[:2]) * 60 + int(last[3:]) + 30
            day.back_at_hotel = f"{minutes // 60:02d}:{minutes % 60:02d}"
    return Schedule(days=days, dropped=[])


def _cost(place, **_kwargs):
    return {
        "place_id": place["id"],
        "place_name": place["name"],
        "total_cost": str(place["cost"]),
        "currency": "EGP",
    }


class PlanGraphTestCase(unittest.TestCase):
    """Fixture: a real graph with faked I/O and an already generated valid plan."""

    initial_message = "Plan my Cairo trip"

    def setUp(self):
        self.plan_prompts = []
        self.decisions = []
        self.search_calls = 0
        self.budget_calls = 0
        self.schedule_calls = []

        self.orchestrator_calls = []

        def orchestrator_ask(**kwargs):
            self.orchestrator_calls.append(kwargs)
            if kwargs.get("response_model") is OrchestratorDecision:
                return self.decisions.pop(0)
            return "Hi!"

        def search_places(city, category):
            self.search_calls += 1
            return [CATALOG[place_id] for place_id in INTEREST_RESULTS.get(category, [])]

        def get_selected_places(selected):
            self.budget_calls += 1
            return [{**CATALOG[item["id"]], "priority": item["priority"]} for item in selected]

        def solve(**kwargs):
            self.schedule_calls.append(kwargs)
            return _fake_schedule(**kwargs)

        self.solve = solve
        patchers = [
            patch.object(orchestrator_module, "ask", side_effect=orchestrator_ask),
            patch.object(validation_module, "ask", side_effect=self.plan_ask),
            patch.object(
                collector_module,
                "geocode_location",
                side_effect=lambda name, context=None: {"name": name, "latitude": 30.04, "longitude": 31.23},
            ),
            patch.object(places_module, "get_places", side_effect=lambda city=None: list(CATALOG.values())),
            patch.object(places_module, "search_places", side_effect=search_places),
            patch.object(budget_module, "get_selected_places", side_effect=get_selected_places),
            patch.object(budget_module, "calculate_place_cost", side_effect=_cost),
            patch.object(scheduler_module, "solve_from_database", side_effect=lambda **kw: self.solve(**kw)),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.graph = create_graph(MemorySaver(), groq_client=object(), embedder=None)
        self.config = {"configurable": {"thread_id": "revision-thread"}}

        first = self.send(self.initial_message, _decision(**INITIAL_REQUIREMENTS))
        self.assertTrue(first["plan_valid"], first.get("validation_errors"))
        self.assertEqual(first["response"], PLAN_TEXT)
        self.first_turn = first
        self.initial = copy.deepcopy(first)
        self.search_calls = self.budget_calls = 0
        self.schedule_calls.clear()

    def plan_ask(self, system_prompt, *_args, **_kwargs):
        """Fake final-plan wording call; records the system prompt."""
        self.plan_prompts.append(system_prompt)
        return PLAN_TEXT

    def send(self, text, decision):
        self.decisions.append(decision)
        return self.graph.invoke({"messages": [{"role": "user", "content": text}]}, config=self.config)

    def plan_place_ids(self, result):
        return {stop["place_id"] for day in result["trip_plan"]["days"] for stop in day["stops"]}

    def assert_plan_unchanged(self, result):
        for key in ("trip_requirements", "selected_places", "budget_summary", "trip_plan", "plan_valid"):
            self.assertEqual(result[key], self.initial[key], key)
        self.assertIsNone(result.get("revision"))


class PlanRevisionTests(PlanGraphTestCase):
    # 1. Date change -> only scheduling and validation rerun.
    def test_date_change_preserves_destination_budget_and_places(self):
        result = self.send("Move the trip to April 1st 2027", _decision(start_date="2027-04-01"))

        self.assertTrue(result["plan_valid"])
        self.assertEqual(
            [day["date"] for day in result["trip_plan"]["days"]],
            ["2027-04-01", "2027-04-02"],
        )
        expected_requirements = {**self.initial["trip_requirements"], "start_date": "2027-04-01"}
        self.assertEqual(result["trip_requirements"], expected_requirements)
        self.assertEqual(result["selected_places"], self.initial["selected_places"])
        self.assertEqual(result["budget_summary"], self.initial["budget_summary"])
        self.assertEqual(self.search_calls, 0)  # places not rerun
        self.assertEqual(self.budget_calls, 0)  # budget not rerun
        self.assertEqual(len(self.schedule_calls), 1)
        self.assertEqual(self.schedule_calls[0]["start_date"], date(2027, 4, 1))
        self.assertTrue(result["response"].startswith("I updated your plan. Changed start date to 2027-04-01."))
        self.assertIn(PLAN_TEXT, result["response"])
        self.assertFalse(result["requires_user_input"])

    # 2. Lower budget -> budget optimization, scheduling, validation rerun.
    def test_lower_budget_recomputes_budget_and_schedule(self):
        self.assertEqual(self.plan_place_ids(self.initial), set(CATALOG))

        result = self.send("Lower my budget to 150 EGP", _decision(budget_amount=150))

        self.assertTrue(result["plan_valid"], result.get("validation_errors"))
        self.assertEqual(self.search_calls, 0)  # selection reused
        self.assertEqual(self.budget_calls, 1)
        self.assertEqual(result["budget_summary"]["total_budget"], 150)
        # Deterministic knapsack: must-visit (100) + cheapest single optional (30).
        included = {place["place_id"] for place in result["budget_summary"]["included_places"]}
        self.assertEqual(included, {"museum-egy", "khan"})
        self.assertEqual(self.plan_place_ids(result), {"museum-egy", "khan"})
        self.assertEqual(result["trip_requirements"]["destination"], "Cairo")
        self.assertEqual(result["trip_requirements"]["start_date"], "2027-03-10")
        self.assertIn("Changed budget to 150", result["response"])

    # 3. Remove a place -> place selection, budget, schedule, validation rerun.
    def test_removing_a_place_recomputes_dependent_stages(self):
        result = self.send("Remove the Egyptian Museum", _decision(remove=["Egyptian Museum"]))

        self.assertTrue(result["plan_valid"], result.get("validation_errors"))
        self.assertGreater(self.search_calls, 0)
        self.assertEqual(self.budget_calls, 1)
        self.assertEqual(len(self.schedule_calls), 1)
        self.assertEqual(result["trip_requirements"]["must_visit_places"], [])
        self.assertIn("museum-egy", result["trip_requirements"]["excluded_place_ids"])
        self.assertNotIn("museum-egy", {place["id"] for place in result["selected_places"]})
        self.assertNotIn("museum-egy", self.plan_place_ids(result))
        self.assertEqual(self.plan_place_ids(result), {"tower", "khan", "museum-cop"})
        self.assertIn("Removed Egyptian Museum.", result["response"])

    def test_show_plan_request_repeats_the_plan_and_never_asks_to_change(self):
        # Bring the plan to 3 days first, then replay the exact request twice.
        self.send("Make it 3 days", _decision(duration_days=3))
        text = "اديني خطه لمده 3 ايام بالاماكن الي اروحها و ايه الانشطه الي اعملها"

        first = self.send(text, _decision())
        second = self.send(text, _decision())

        for result in (first, second):
            self.assertEqual(result["response"], PLAN_TEXT)
            self.assertFalse(result["requires_user_input"])
            self.assertIsNone(result.get("clarification_prompt"))
            self.assertTrue(result["plan_valid"])
            self.assertNotIn("ما الذي تودّ تغييره", result["response"])

    def test_removing_an_optional_place_keeps_it_out(self):
        result = self.send("Drop Cairo Tower", _decision(remove=["Cairo Tower"]))

        self.assertTrue(result["plan_valid"], result.get("validation_errors"))
        self.assertNotIn("tower", self.plan_place_ids(result))
        self.assertEqual(result["trip_requirements"]["must_visit_places"], ["Egyptian Museum"])

    # 4. Ambiguous edits ask for clarification and change nothing.
    def test_ambiguous_place_removal_asks_without_changing_plan(self):
        result = self.send("Remove the museum", _decision(remove=["museum"]))

        self.assertEqual(
            result["response"],
            "Which place should I remove: 'Egyptian Museum' or 'Coptic Museum'?",
        )
        self.assertTrue(result["requires_user_input"])
        self.assert_plan_unchanged(result)
        self.assertEqual((self.search_calls, self.budget_calls, len(self.schedule_calls)), (0, 0, 0))

    def test_llm_clarification_for_vague_change_keeps_plan(self):
        question = "What budget would you like instead?"
        result = self.send("Make it cheaper", _decision(clarification=question))

        self.assertEqual(result["response"], question)
        self.assertTrue(result["requires_user_input"])
        self.assert_plan_unchanged(result)

    def test_multi_city_destination_overrides_a_model_clarification(self):
        # "عاوز الخطه يبقى فيها كل اماكن الاقصر و اسوان" is unambiguous: both
        # cities are named. The model asked which Aswan places to add, so the
        # plan never gained Aswan.
        result = self.send(
            "عاوز الخطه يبقى فيها كل اماكن الاقصر و اسوان",
            _decision(
                destination="Aswan",
                clarification="هل تريد إضافة أماكن محددة في أسوان؟",
            ),
        )

        self.assertTrue(result["plan_valid"], result.get("validation_errors"))
        self.assertIsNone(result.get("clarification_prompt"))
        self.assertFalse(result["requires_user_input"])
        self.assertEqual(
            result["trip_requirements"]["destination"], "Luxor, Aswan"
        )
        # A successful revision clears its snapshot and writes the summary.
        self.assertIn("حدّثتُ خطتك", result["response"])
        self.assertIn("الأقصر، أسوان", result["response"])

    def test_inexact_new_date_asks_instead_of_guessing(self):
        result = self.send("Move it to April", _decision(start_date="April"))

        self.assertIn("exact start date", result["response"])
        self.assert_plan_unchanged(result)

    # 5. Failed revisions leave the previous valid plan intact.
    def test_failed_revision_keeps_previous_plan(self):
        def broken_solver(**_kwargs):
            raise RuntimeError("route service crashed")

        self.solve = broken_solver
        result = self.send("Lower my budget to 150 EGP", _decision(budget_amount=150))

        self.assert_plan_unchanged(result)
        self.assertTrue(result["response"].startswith("I couldn't apply that change."))
        self.assertTrue(result["response"].endswith("Your current plan has not been changed."))
        saved = self.graph.get_state(self.config).values
        self.assertEqual(saved["trip_plan"], self.initial["trip_plan"])
        self.assertEqual(saved["budget_summary"], self.initial["budget_summary"])
        self.assertIsNone(saved.get("revision"))

    def test_unexpected_exception_rolls_back(self):
        def crash(**_kwargs):
            raise KeyError("unexpected")

        self.solve = crash
        result = self.send("Two people now", _decision(traveler_count=2))

        self.assert_plan_unchanged(result)
        self.assertIn("Your current plan has not been changed.", result["response"])

    def test_budget_below_must_visit_cost_keeps_previous_plan(self):
        result = self.send("Budget 50 EGP", _decision(budget_amount=50))

        self.assert_plan_unchanged(result)
        self.assertIsNone(result["pending_budget_decision"])
        self.assertIn("exceed your budget", result["response"])
        self.assertTrue(result["requires_user_input"])

    def test_next_revision_after_failure_starts_from_previous_plan(self):
        self.solve = lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("down"))
        self.send("Lower my budget to 150 EGP", _decision(budget_amount=150))

        self.solve = lambda **kw: (self.schedule_calls.append(kw), _fake_schedule(**kw))[1]
        result = self.send("Move the trip to April 1st 2027", _decision(start_date="2027-04-01"))

        self.assertTrue(result["plan_valid"])
        self.assertEqual(result["trip_requirements"]["budget_amount"], 300)
        self.assertEqual(result["trip_plan"]["days"][0]["date"], "2027-04-01")

    def test_interrupted_revision_is_restored_next_turn(self):
        # Simulate a crash that left a half-applied revision in the checkpoint.
        snapshot = {key: copy.deepcopy(self.initial.get(key)) for key in ("trip_plan", "trip_requirements")}
        self.graph.update_state(
            self.config,
            {
                "revision": {"start": "scheduler", "snapshot": snapshot, "changes": []},
                "trip_plan": {"days": []},
                "trip_requirements": {**self.initial["trip_requirements"], "start_date": "2030-01-01"},
            },
        )
        result = self.send("thanks", _decision(intent="end"))

        self.assertEqual(result["trip_plan"], self.initial["trip_plan"])
        self.assertEqual(result["trip_requirements"], self.initial["trip_requirements"])
        self.assertIsNone(result.get("revision"))

    def test_knowledge_question_with_plan_is_not_a_revision(self):
        decision = OrchestratorDecision(
            intent="rag",
            trip_updates=TripRequirements(),
            knowledge_question="Is the Egyptian Museum open on Fridays?",
        )
        with patch("agent.agents.rag.rag.ask", return_value="Yes."):
            result = self.send("Is the Egyptian Museum open on Fridays?", decision)

        self.assertEqual(result["response"], "Yes.")
        self.assert_plan_unchanged(result)


def test_revision_summary_localizes_a_multi_city_destination():
    from agent.agents.revision.agent import _describe

    assert _describe("destination", "Luxor, Aswan", {}, "ar") == (
        "تم تغيير الوجهة إلى الأقصر، أسوان."
    )


if __name__ == "__main__":
    unittest.main()
