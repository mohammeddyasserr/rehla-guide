"""Scheduler honesty tests: real durations, unknown hours, unknown travel."""

import os
import sys
import unittest
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.scheduler.agent import (
    Place,
    _place_from_database,
    solve_schedule,
)


def _record(**overrides):
    record = {
        "id": "place-1",
        "name": "Test Site",
        "latitude": 30.0,
        "longitude": 31.0,
        "opening_hours": {},
        "average_visit": 30,
        "hours_status": "unknown",
    }
    record.update(overrides)
    return record


class PlaceFromDatabaseTests(unittest.TestCase):
    def test_unknown_hours_are_not_marked_closed(self):
        place = _place_from_database(
            _record(opening_hours={}, hours_status="unknown")
        )

        self.assertEqual(place.closed_weekdays, ())
        self.assertEqual(place.hours_status, "unknown")
        self.assertGreaterEqual(place.closes - place.opens, 12 * 60)

    def test_short_dataset_duration_is_preserved(self):
        place = _place_from_database(_record(average_visit=30))
        self.assertEqual(place.visit_min, 30)
        self.assertEqual(place.duration_source, "dataset")

    def test_conditional_hours_are_not_treated_as_closed_weekdays(self):
        # A place with conditional hours (for example Ramadan hours) is not
        # closed on weekdays that have no explicit entry.
        place = _place_from_database(
            _record(
                opening_hours={"monday": {"open": "09:00", "close": "17:00"}},
                hours_status="conditional",
            )
        )

        self.assertEqual(place.closed_weekdays, ())
        self.assertIn(0, place.opening_windows)

    def test_known_hours_mark_missing_weekdays_closed(self):
        place = _place_from_database(
            _record(
                opening_hours={"monday": {"open": "09:00", "close": "17:00"}},
                hours_status="derived",
            )
        )

        self.assertIn(1, place.closed_weekdays)
        self.assertNotIn(0, place.closed_weekdays)


class SolveScheduleTests(unittest.TestCase):
    MONDAY = date(2026, 12, 7)

    def _place(self, **overrides):
        values = {
            "id": "place-1",
            "lat": 30.0,
            "lng": 31.0,
            "visit_min": 30,
            "name": "Test Site",
            "hours_status": "unknown",
        }
        values.update(overrides)
        return Place(**values)

    def test_short_visit_is_not_floored_to_90_minutes(self):
        schedule = solve_schedule(
            hotel=(30.0, 31.0),
            places=[self._place()],
            num_days=1,
            start_date=self.MONDAY,
            travel_matrix=[[0, 0], [0, 0]],
        )

        stop = schedule.days[0].stops[0]
        self.assertEqual(stop.visit_duration, 30)
        self.assertEqual(stop.arrive, "08:00")
        self.assertEqual(stop.leave, "08:30")

    def test_every_day_gets_a_visit_when_places_allow_it(self):
        places = [self._place(id=f"place-{index}") for index in range(1, 5)]
        matrix = [[0] * 5 for _ in range(5)]

        schedule = solve_schedule(
            hotel=(30.0, 31.0),
            places=places,
            num_days=3,
            start_date=self.MONDAY,
            travel_matrix=matrix,
            time_limit_s=1,
        )

        self.assertTrue(all(day.stops for day in schedule.days), schedule.days)

    def test_too_few_places_still_produces_a_plan_with_a_free_day_warning(self):
        places = [self._place(id=f"place-{index}") for index in range(1, 3)]
        matrix = [[0] * 3 for _ in range(3)]

        schedule = solve_schedule(
            hotel=(30.0, 31.0),
            places=places,
            num_days=3,
            start_date=self.MONDAY,
            travel_matrix=matrix,
            time_limit_s=1,
        )

        self.assertEqual(len(schedule.days), 3)
        free_days = [day for day in schedule.days if not day.stops]
        self.assertTrue(free_days)
        self.assertTrue(
            all(
                any("no visits" in warning.casefold() for warning in day.warnings)
                for day in free_days
            )
        )

    def test_unknown_hours_are_reported_not_assumed_closed(self):
        schedule = solve_schedule(
            hotel=(30.0, 31.0),
            places=[self._place()],
            num_days=1,
            start_date=self.MONDAY,
            travel_matrix=[[0, 0], [0, 0]],
        )

        stop = schedule.days[0].stops[0]
        self.assertEqual(stop.opening_status, "unknown")
        self.assertTrue(
            any("unknown" in warning.casefold() for warning in schedule.days[0].warnings)
        )

    def test_single_day_opening_window_is_honoured(self):
        place = self._place(
            hours_status="derived",
            opening_windows={0: (13 * 60, 17 * 60)},
            opens=13 * 60,
            closes=17 * 60,
        )

        schedule = solve_schedule(
            hotel=(30.0, 31.0),
            places=[place],
            num_days=1,
            start_date=self.MONDAY,
            travel_matrix=[[0, 0], [0, 0]],
        )

        stop = schedule.days[0].stops[0]
        self.assertEqual(stop.arrive, "13:00")
        self.assertEqual(stop.opening_status, "open")

    def test_unknown_road_leg_is_not_invented(self):
        schedule = solve_schedule(
            hotel=(30.0, 31.0),
            places=[self._place()],
            num_days=1,
            start_date=self.MONDAY,
            travel_matrix=[[0, None], [None, 0]],
        )

        stop = schedule.days[0].stops[0]
        self.assertIsNone(stop.travel_from_prev_min)
        self.assertEqual(stop.travel_source, "unknown")

    def test_travel_source_is_labelled(self):
        from agent.agents.scheduler.agent import travel_matrix_from_osrm  # noqa: F401

        schedule = solve_schedule(
            hotel=(30.0, 31.0),
            places=[self._place()],
            num_days=1,
            start_date=self.MONDAY,
            travel_matrix=[[0, 12], [12, 0]],
            travel_source="estimate",
        )

        self.assertEqual(schedule.travel_source, "estimate")
        self.assertEqual(schedule.days[0].stops[0].travel_source, "estimate")


class DestinationWarningTests(unittest.TestCase):
    def test_destination_warnings_reach_the_final_plan(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from agent.agents.scheduler import agent as scheduler_module

        warning = (
            "A 2-day trip cannot cover every city you named; this plan leaves out "
            "Siwa Oasis. Add more days to include them."
        )
        state = {
            "response_language": "en",
            "destination_warnings": [warning],
            "trip_requirements": {
                "destination": "Egypt",
                "duration_days": 2,
                "start_date": "2026-12-15",
                "starting_point": {"latitude": 30.0, "longitude": 31.0},
            },
            "budget_summary": {
                "status": "success",
                "currency": "EGP",
                "included_places": [
                    {"place_id": "p1", "place_name": "Karnak", "priority": "optional"}
                ],
            },
        }
        schedule = SimpleNamespace(days=[], warnings=[], travel_source="osrm", dropped=[])

        with patch.object(scheduler_module, "solve_from_database", return_value=schedule):
            result = scheduler_module.scheduler_agent(state)

        self.assertEqual(result["agent_results"]["scheduler"]["status"], "success")
        self.assertIn(warning, result["trip_plan"]["warnings"])


if __name__ == "__main__":
    unittest.main()
