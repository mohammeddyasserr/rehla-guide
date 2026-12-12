"""Partial-budget behaviour: unknown prices are never zero and never crash."""

import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.budget import agent as budget_agent_module
from agent.agents.budget.agent import budget_agent
from agent.tools.budget import calculate_place_cost


PRICED_PLACE = {
    "id": "priced-1",
    "name": "Priced Museum",
    "priority": "must_visit",
    "ticket_price": {
        "egyptian_adult": {"amount": 80, "currency": "EGP"},
        "foreigner_adult": {"amount": 80, "currency": "EGP"},
    },
}

UNPRICED_PLACE = {
    "id": "unpriced-1",
    "name": "Unpriced Temple",
    "priority": "must_visit",
    "ticket_price": {},
}


class CalculatePlaceCostTests(unittest.TestCase):
    def test_missing_adult_price_is_unknown_not_free(self):
        result = calculate_place_cost(
            place={"id": "x", "name": "Mystery Site", "ticket_price": {}},
            travelers_count=2,
            children_count=0,
            nationality="egyptian",
            target_currency="EGP",
        )

        self.assertIsNone(result["total_cost"])
        self.assertFalse(result["priced"])
        self.assertEqual(result["price_status"], "unknown")
        self.assertIn("adult_price", result["unknown_components"])
        self.assertTrue(result["warnings"])

    def test_foreigner_only_price_does_not_apply_to_egyptians(self):
        result = calculate_place_cost(
            place={
                "id": "x",
                "name": "Foreigner Only",
                "ticket_price": {
                    "foreigner_adult": {"amount": 200, "currency": "EGP"}
                },
            },
            travelers_count=1,
            children_count=0,
            nationality="egyptian",
            target_currency="EGP",
        )

        self.assertIsNone(result["total_cost"])
        self.assertEqual(result["price_status"], "unknown")
        self.assertTrue(
            any("foreign" in warning.casefold() for warning in result["warnings"])
        )

    def test_missing_child_price_keeps_known_adult_cost_partial(self):
        result = calculate_place_cost(
            place=PRICED_PLACE,
            travelers_count=3,
            children_count=1,
            nationality="egyptian",
            target_currency="EGP",
        )

        self.assertFalse(result["priced"])
        self.assertEqual(result["price_status"], "partial")
        self.assertEqual(result["total_cost"], "160")
        self.assertEqual(result["adult_unit_price"], "80")
        self.assertIsNone(result["child_unit_price"])
        self.assertIn("child_price", result["unknown_components"])


class BudgetAgentPartialTests(unittest.TestCase):
    def setUp(self):
        patchers = [
            patch.object(
                budget_agent_module,
                "get_selected_places",
                side_effect=lambda selected: [PRICED_PLACE, UNPRICED_PLACE],
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _state(self):
        return {
            "trip_requirements": {
                "budget_amount": 1000,
                "budget_currency": "EGP",
                "traveler_count": 1,
                "children_count": 0,
                "nationality": "egyptian",
            },
            "selected_places": [
                {"id": PRICED_PLACE["id"], "priority": "must_visit"},
                {"id": UNPRICED_PLACE["id"], "priority": "must_visit"},
            ],
            "messages": [{"role": "user", "content": "plan my trip"}],
        }

    def test_missing_price_returns_partial_budget_instead_of_failing(self):
        result = budget_agent(self._state())

        summary = result["budget_summary"]
        self.assertFalse(result["requires_user_input"])
        self.assertEqual(summary["status"], "success")
        self.assertEqual(summary["budget_status"], "partial")
        self.assertFalse(summary["price_complete"])
        self.assertEqual(summary["estimated_total"], 80.0)
        self.assertEqual(summary["confirmed_total"], 80.0)
        self.assertEqual(len(summary["unknown_costs"]), 1)
        self.assertEqual(summary["unknown_costs"][0]["place_id"], UNPRICED_PLACE["id"])
        self.assertTrue(summary["budget_warnings"])
        included_ids = {place["place_id"] for place in summary["included_places"]}
        self.assertEqual(
            included_ids, {PRICED_PLACE["id"], UNPRICED_PLACE["id"]}
        )

    def test_no_budget_is_optional_and_includes_every_place(self):
        state = self._state()
        # No budget, no currency, no stated nationality: all optional.
        state["trip_requirements"] = {
            "traveler_count": 1,
            "children_count": 0,
            "nationality_assumed": True,
        }

        result = budget_agent(state)

        summary = result["budget_summary"]
        self.assertFalse(result["requires_user_input"])
        self.assertIsNone(result.get("pending_budget_decision"))
        self.assertEqual(summary["status"], "success")
        # Every selected place is included; nothing is dropped for a limit
        # that was never given.
        included_ids = {place["place_id"] for place in summary["included_places"]}
        self.assertEqual(
            included_ids, {PRICED_PLACE["id"], UNPRICED_PLACE["id"]}
        )
        self.assertEqual(summary["estimated_total"], 80.0)
        warnings = " ".join(summary["budget_warnings"])
        self.assertIn("No budget was provided", warnings)
        self.assertIn("foreign-visitor", warnings)



class LocalEquivalentTests(unittest.TestCase):
    @patch("agent.tools.budget.get_exchange_rate", return_value=Decimal("1.75"))
    def test_foreign_currency_cost_keeps_source_amount(self, _rate):
        result = calculate_place_cost(
            place=PRICED_PLACE,
            travelers_count=2,
            children_count=0,
            nationality="egyptian",
            target_currency="SAR",
        )

        self.assertEqual(Decimal(result["total_cost"]), Decimal("280"))
        self.assertEqual(result["currency"], "SAR")
        self.assertEqual(Decimal(result["native_total_cost"]), Decimal("160"))
        self.assertEqual(result["native_currency"], "EGP")

    @patch("agent.tools.budget.get_exchange_rate", return_value=Decimal("1.75"))
    def test_budget_summary_reports_the_local_equivalent(self, _rate):
        with patch.object(
            budget_agent_module,
            "get_selected_places",
            return_value=[PRICED_PLACE],
        ):
            result = budget_agent({
                "trip_requirements": {
                    "budget_amount": 1000,
                    "budget_currency": "SAR",
                    "traveler_count": 2,
                    "children_count": 0,
                    "nationality": "egyptian",
                },
                "selected_places": [
                    {"id": PRICED_PLACE["id"], "priority": "must_visit"}
                ],
                "messages": [{"role": "user", "content": "plan my trip"}],
            })

        summary = result["budget_summary"]
        self.assertEqual(summary["estimated_total"], 280.0)
        self.assertEqual(
            summary["local_equivalent"],
            {"amount": 160.0, "currency": "EGP"},
        )


if __name__ == "__main__":
    unittest.main()
