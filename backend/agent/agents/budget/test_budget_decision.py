import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.budget import agent as budget_agent_module
from agent.agents.budget.agent import budget_agent


PLACE = {
    "id": "place-1",
    "name": "National Museum of Egyptian Civilization",
    "priority": "must_visit",
}


def _calculate_place_cost(**_kwargs):
    return {
        "place_id": PLACE["id"],
        "place_name": PLACE["name"],
        "adults_count": 1,
        "children_count": 0,
        "adult_unit_price": "80",
        "child_unit_price": "0",
        "total_cost": "80",
        "currency": "EGP",
    }


def _state(message, budget=1.5, pending=None):
    return {
        "trip_requirements": {
            "budget_amount": budget,
            "budget_currency": "EGP",
            "traveler_count": 1,
            "children_count": 0,
            "nationality": "egyptian",
        },
        "selected_places": [{"id": PLACE["id"], "priority": "must_visit"}],
        "messages": [{"role": "user", "content": message}],
        "pending_budget_decision": pending,
    }


class BudgetDecisionTests(unittest.TestCase):
    def setUp(self):
        patchers = [
            patch.object(
                budget_agent_module,
                "get_selected_places",
                side_effect=lambda selected: [PLACE],
            ),
            patch.object(
                budget_agent_module,
                "calculate_place_cost",
                side_effect=_calculate_place_cost,
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_first_over_budget_response_remembers_the_required_amount(self):
        result = budget_agent(_state("my budget is 1.5 EGP"))

        self.assertTrue(result["requires_user_input"])
        self.assertIn("exceed your budget", result["response"])
        self.assertEqual(
            result["pending_budget_decision"],
            {"required_amount": 80.0, "currency": "EGP"},
        )

    def test_keep_places_increases_budget_and_continues(self):
        result = budget_agent(
            _state(
                "keep the places",
                pending={"required_amount": 80, "currency": "EGP"},
            )
        )

        self.assertFalse(result["requires_user_input"])
        self.assertEqual(result["budget_summary"]["status"], "success")
        self.assertEqual(result["budget_summary"]["total_budget"], 80)
        self.assertEqual(result["trip_requirements"]["budget_amount"], 80)
        self.assertIsNone(result["pending_budget_decision"])

    def test_increase_budget_is_treated_as_acceptance(self):
        result = budget_agent(
            _state(
                "increase the budget",
                pending={"required_amount": 80, "currency": "EGP"},
            )
        )

        self.assertFalse(result["requires_user_input"])
        self.assertEqual(result["trip_requirements"]["budget_amount"], 80)

    def test_negative_reply_keeps_the_budget_question(self):
        result = budget_agent(
            _state(
                "no, I don't want to increase it",
                pending={"required_amount": 80, "currency": "EGP"},
            )
        )

        self.assertTrue(result["requires_user_input"])
        self.assertEqual(result["trip_requirements"]["budget_amount"], 1.5)
        self.assertEqual(
            result["pending_budget_decision"],
            {"required_amount": 80.0, "currency": "EGP"},
        )

    def test_remove_place_is_not_treated_as_acceptance(self):
        result = budget_agent(
            _state(
                "remove the museum",
                pending={"required_amount": 80, "currency": "EGP"},
            )
        )

        self.assertTrue(result["requires_user_input"])
        self.assertEqual(result["trip_requirements"]["budget_amount"], 1.5)

    def test_pending_decision_is_ignored_for_another_currency(self):
        result = budget_agent(
            _state(
                "keep the places",
                pending={"required_amount": 80, "currency": "USD"},
            )
        )

        self.assertTrue(result["requires_user_input"])
        self.assertEqual(result["trip_requirements"]["budget_amount"], 1.5)


if __name__ == "__main__":
    unittest.main()
