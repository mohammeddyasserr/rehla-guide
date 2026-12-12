"""Phase 3 (G6/G7/G8): rules as data, solver quality, activities."""

from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.scheduler.agent import Place, solve_multi_city, solve_schedule  # noqa: E402
from agent.tools.activities import all_activities, activities_for_city  # noqa: E402
from agent.tools.itinerary_planning import allocate_days, cluster_cities  # noqa: E402
from agent.tools.travel_table import lookup_city_pair  # noqa: E402


def _place(
    index: str,
    *,
    city: str = "Testville",
    lat: float = 30.0,
    lng: float = 31.0,
    minutes: int = 90,
    sub_area: str | None = None,
    name: str | None = None,
) -> Place:
    return Place(
        id=index,
        lat=lat,
        lng=lng,
        visit_min=minutes,
        name=name or index,
        city=city,
        sub_area=sub_area,
    )


def _zero_matrix(size: int) -> list[list[int]]:
    return [[0] * size for _ in range(size)]


def test_city_pair_table_labels_the_luxor_aswan_estimate():
    leg = lookup_city_pair("Luxor", "Aswan")
    assert leg is not None
    assert 180 <= leg.duration_min <= 210
    assert leg.source == "curated_estimate"
    assert leg.label == "estimate"

    reverse = lookup_city_pair("Aswan", "Luxor")
    assert reverse is not None and reverse.duration_min == leg.duration_min


def test_explicit_city_base_overrides_distance():
    # The two cities are far apart but the data says they share one hotel base.
    clusters = cluster_cities(
        {
            "Alpha": (30.0, 31.0),
            "Beta": (10.0, 10.0),
            "Gamma": (45.0, 60.0),
        },
        bases={"Alpha": "shared", "Beta": "shared", "Gamma": "gamma"},
    )
    assert ["Alpha", "Beta"] in clusters
    assert ["Gamma"] in clusters


def test_sub_areas_are_not_split_across_days_when_avoidable():
    places = [
        _place("east-1", sub_area="east_bank", lat=25.71, lng=32.65),
        _place("east-2", sub_area="east_bank", lat=25.70, lng=32.64),
        _place("west-1", sub_area="west_bank", lat=25.73, lng=32.60),
        _place("west-2", sub_area="west_bank", lat=25.74, lng=32.61),
    ]
    schedule = solve_schedule(
        hotel=(25.69, 32.64),
        places=places,
        num_days=2,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(5),
        activities=[],
    )

    areas_per_day = []
    for day in schedule.days:
        areas_per_day.append({
            next(place.sub_area for place in places if place.id == stop.place_id)
            for stop in day.stops
            if stop.kind == "place"
        })
    assert areas_per_day == [{"east_bank"}, {"west_bank"}]


def test_large_sub_area_is_not_split_when_one_area_per_day_exists():
    # Cairo: five Islamic-Cairo places, two Old-Cairo places and one Downtown
    # place over three days. The Islamic group is larger than the per-day
    # target, but there are three areas for three days, so it must stay on one
    # day (D6). Previously the group was chunked across days 2 and 3.
    places = [
        _place(f"islamic-{index}", minutes=30, sub_area="islamic_cairo")
        for index in range(5)
    ] + [
        _place(f"old-{index}", minutes=30, sub_area="old_cairo")
        for index in range(2)
    ] + [
        _place("downtown-1", minutes=30, sub_area="downtown")
    ]
    schedule = solve_schedule(
        hotel=(30.04, 31.24),
        places=places,
        num_days=3,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(9),
        activities=[],
    )

    areas_per_day = []
    for day in schedule.days:
        areas_per_day.append({
            next(place.sub_area for place in places if place.id == stop.place_id)
            for stop in day.stops
            if stop.kind == "place"
        })
    assert areas_per_day.count({"islamic_cairo"}) == 1
    assert areas_per_day.count({"old_cairo"}) == 1
    assert {"downtown"} in areas_per_day


def test_lunch_is_removed_when_only_one_visit_fits():
    # The day starts at 13:00 with two long visits. Lunch is reserved before
    # the first visit, but the second visit never fits, leaving lunch plus a
    # single visit. The retry must drop the phantom lunch.
    places = [
        _place("a", minutes=180, lat=30.001),
        _place("b", minutes=180, lat=30.002),
    ]
    schedule = solve_schedule(
        hotel=(30.0, 31.0),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(3),
        activities=[],
        first_day_start=13 * 60,
    )

    day = schedule.days[0]
    assert day.item_count == 1
    assert not any(stop.kind == "lunch" for stop in day.stops)
    assert any(stop.kind == "place" for stop in day.stops)


def test_tight_trip_rebalances_to_two_visits_per_day():
    # Three areas of 3, 2 and 1 places over three days: there is no spare
    # place, so leaving the smallest area on its own would give one visit on
    # day 3. With zero slack the daily minimum wins; with slack the existing
    # D6 test keeps every area intact.
    places = [
        _place(f"islamic-{index}", minutes=30, sub_area="islamic_cairo", lat=30.04 + index * 0.001)
        for index in range(3)
    ] + [
        _place(f"old-{index}", minutes=30, sub_area="old_cairo", lat=30.00 + index * 0.001)
        for index in range(2)
    ] + [
        _place("downtown-1", minutes=30, sub_area="downtown", lat=30.05)
    ]
    schedule = solve_schedule(
        hotel=(30.04, 31.24),
        places=places,
        num_days=3,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(7),
        activities=[],
    )

    assert [day.item_count for day in schedule.days] == [2, 2, 2]


def test_daily_window_lunch_and_minimum_items():
    places = [
        _place(f"p{index}", minutes=120, lat=30.0 + index * 0.001)
        for index in range(1, 10)
    ]
    schedule = solve_schedule(
        hotel=(30.0, 31.0),
        places=places,
        num_days=3,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(10),
        activities=[],
    )

    for day in schedule.days:
        assert day.item_count == 3
        assert any(stop.kind == "lunch" for stop in day.stops)
        for stop in day.stops:
            assert "08:00" <= stop.arrive <= "18:00"
            assert "08:00" <= stop.leave <= "18:00"


def test_three_long_items_reach_the_afternoon_target():
    places = [
        _place(f"p{index}", minutes=120, lat=30.0 + index * 0.001)
        for index in range(1, 4)
    ]
    schedule = solve_schedule(
        hotel=(30.0, 31.0),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(4),
        activities=[],
    )

    day = schedule.days[0]
    assert day.item_count == 3
    assert day.end_time >= "14:00"


def test_overflowing_places_are_dropped_with_a_reason():
    places = [
        _place(f"p{index}", minutes=120, lat=30.0 + index * 0.001)
        for index in range(1, 9)
    ]
    schedule = solve_schedule(
        hotel=(30.0, 31.0),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(9),
        activities=[],
    )

    assert schedule.dropped
    assert all(schedule.dropped_reasons.get(place_id) for place_id in schedule.dropped)


def test_activities_are_placed_and_flagged_optional():
    places = [
        _place("aswan-1", city="Aswan", minutes=120, lat=24.08, lng=32.89),
        _place("aswan-2", city="Aswan", minutes=120, lat=24.09, lng=32.90),
    ]
    schedule = solve_schedule(
        hotel=(24.08, 32.89),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(3),
    )

    activity_stops = [
        stop for day in schedule.days for stop in day.stops if stop.kind == "activity"
    ]
    assert activity_stops
    assert any(stop.optional for stop in activity_stops)
    assert all(stop.price is None for stop in activity_stops)


def test_excursion_is_skipped_when_its_place_is_already_selected():
    places = [
        _place("abu-simbel", city="Aswan", minutes=180, name="Abu Simbel Temples"),
    ]
    schedule = solve_schedule(
        hotel=(24.08, 32.89),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(2),
    )

    activity_ids = {
        stop.place_id
        for day in schedule.days
        for stop in day.stops
        if stop.kind == "activity"
    }
    assert "activity:aswan_abu_simbel_day_trip" not in activity_ids


def test_seeded_activities_are_marked_unverified():
    activities = all_activities()
    assert activities
    assert all(activity.verified is False for activity in activities)
    assert activities_for_city("Luxor")
    assert activities_for_city("Aswan")


def test_two_days_still_cover_two_cities_with_a_transfer_block():
    from unittest.mock import patch

    from agent.agents.scheduler import agent as scheduler_module

    places = [
        _place("luxor-1", city="Luxor", lat=25.71, lng=32.65),
        _place("luxor-2", city="Luxor", lat=25.70, lng=32.64),
        _place("aswan-1", city="Aswan", lat=24.08, lng=32.89),
        _place("aswan-2", city="Aswan", lat=24.09, lng=32.90),
    ]
    with patch.object(
        scheduler_module, "travel_matrix_from_osrm",
        side_effect=lambda hotel, items: _zero_matrix(len(items) + 1),
    ):
        schedule = solve_multi_city(
            hotel=(25.69, 32.64),
            places=places,
            num_days=2,
            start_date=date(2026, 12, 15),
            lang="en",
        )

    assert schedule is not None
    cities = {
        stop.city
        for day in schedule.days
        for stop in day.stops
        if stop.kind == "place"
    }
    assert {"Luxor", "Aswan"} <= cities
    transfer = schedule.days[1].stops[0]
    assert transfer.kind == "transfer"
    assert transfer.travel_from_prev_min == 200
    assert transfer.travel_source == "estimate"
    assert any("compressed trip" in warning for warning in schedule.warnings)


def test_few_days_drop_extra_cities_with_a_reason():
    allocation = allocate_days(
        {"Luxor": 5, "Aswan": 4, "Alexandria": 3, "Cairo, Giza": 9},
        2,
    )

    assert sum(allocation.values()) == 2
    assert set(allocation) == {"Cairo, Giza", "Luxor"}


def test_travel_after_lunch_is_counted():
    places = [
        _place("p1", minutes=230, lat=30.0, lng=31.0),
        _place("p2", minutes=60, lat=30.01, lng=31.01),
    ]
    matrix = [[0, 10, 15], [10, 0, 15], [15, 15, 0]]

    schedule = solve_schedule(
        hotel=(30.0, 31.0),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=matrix,
        activities=[],
    )

    day = schedule.days[0]
    lunch = next(stop for stop in day.stops if stop.kind == "lunch")
    second = next(stop for stop in day.stops if stop.place_id == "p2")
    lunch_end = int(lunch.leave[:2]) * 60 + int(lunch.leave[3:])
    second_start = int(second.arrive[:2]) * 60 + int(second.arrive[3:])
    assert second_start >= lunch_end + 15
    assert second.travel_from_prev_min == 15


def test_return_time_follows_the_last_activity():
    places = [
        _place("aswan-1", city="Aswan", minutes=90, lat=24.08, lng=32.89),
        _place("aswan-2", city="Aswan", minutes=90, lat=24.09, lng=32.90),
    ]

    schedule = solve_schedule(
        hotel=(24.08, 32.89),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(3),
    )

    day = schedule.days[0]
    last_visit = [stop for stop in day.stops if stop.kind in {"place", "activity"}][-1]
    assert last_visit.kind == "activity"
    assert day.back_at_hotel >= last_visit.leave


def test_synthetic_city_pair_reads_from_the_data_table():
    from unittest.mock import patch

    from agent.agents.scheduler import agent as scheduler_module
    from agent.tools.travel_table import TravelLeg

    places = [
        _place("alpha-1", city="Alphaville", lat=10.0, lng=10.0),
        _place("beta-1", city="Betatown", lat=20.0, lng=20.0),
    ]
    leg = TravelLeg(
        origin="Alphaville",
        destination="Betatown",
        mode="road",
        duration_min=95,
        source="curated_estimate",
        label="estimate",
    )
    with patch.object(
        scheduler_module, "travel_matrix_from_osrm",
        side_effect=lambda hotel, items: _zero_matrix(len(items) + 1),
    ), patch.object(scheduler_module, "lookup_city_pair", return_value=leg):
        schedule = solve_multi_city(
            hotel=(10.0, 10.0),
            places=places,
            num_days=2,
            start_date=date(2026, 12, 15),
            lang="en",
        )

    assert schedule is not None
    transfer = schedule.days[1].stops[0]
    assert transfer.kind == "transfer"
    assert transfer.travel_from_prev_min == 95
    assert transfer.travel_source == "estimate"


def test_must_visit_places_that_do_not_fit_are_reported_not_fatal():
    from types import SimpleNamespace
    from unittest.mock import patch

    from agent.agents.scheduler import agent as scheduler_module
    from agent.agents.scheduler.agent import DayPlan, Schedule, Stop

    day = DayPlan(
        day=1,
        date="2026-12-15",
        stops=[Stop(place_id="p1", arrive="09:00", leave="10:00", travel_from_prev_min=0, kind="place")],
        item_count=1,
    )
    schedule = Schedule(
        days=[day],
        dropped=["p2"],
        dropped_reasons={"p2": "it did not fit inside the daily visiting window"},
    )
    state = {
        "response_language": "en",
        "trip_requirements": {
            "destination": "Luxor, Aswan",
            "duration_days": 1,
            "start_date": "2026-12-15",
            "starting_point": {"latitude": 25.69, "longitude": 32.64},
        },
        "budget_summary": {
            "status": "success",
            "included_places": [
                {"place_id": "p1", "place_name": "Karnak", "priority": "must_visit"},
                {"place_id": "p2", "place_name": "Philae", "priority": "must_visit"},
            ],
        },
    }

    with patch.object(scheduler_module, "solve_from_database", return_value=schedule):
        result = scheduler_module.scheduler_agent(state)

    assert result["agent_results"]["scheduler"]["status"] == "success"
    plan = result["trip_plan"]
    assert plan["dropped_places"][0]["place_id"] == "p2"
    assert plan["dropped_places"][0]["reason"]
    assert len(plan["warnings"]) <= 3


def test_duration_notes_go_to_logs_not_user_warnings():
    place = _place("p1", minutes=60)
    place.duration_source = "default"

    schedule = solve_schedule(
        hotel=(30.0, 31.0),
        places=[place],
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=_zero_matrix(2),
        activities=[],
    )

    stop = schedule.days[0].stops[0]
    assert stop.warnings == []
    assert any("neutral 60-minute default" in line for line in schedule.logs)


def test_first_visit_after_a_transfer_never_starts_before_it_ends():
    places = [_place("aswan-1", city="Aswan", minutes=90, lat=24.08, lng=32.89)]
    matrix = [[0, 15], [15, 0]]

    schedule = solve_schedule(
        hotel=(24.08, 32.89),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
        travel_matrix=matrix,
        activities=[],
        # Transfer Luxor -> Aswan arrives at 11:20.
        first_day_start=11 * 60 + 20,
    )

    day = schedule.days[0]
    # The window stays the configured one even though the day starts later.
    assert day.window_start == "08:00"
    assert day.window_end == "18:00"
    assert day.stops[0].arrive == "11:35"
    assert day.stops[0].travel_from_prev_min == 15


def test_long_transfer_day_does_not_leave_a_city_with_no_visits():
    from unittest.mock import patch

    from agent.agents.scheduler import agent as scheduler_module

    places = [
        _place(f"alpha-{index}", city="Alpha", lat=10.0 + index * 0.001, lng=10.0)
        for index in range(6)
    ]
    places.append(_place("beta-1", city="Beta", lat=20.0, lng=20.0))
    places.extend([
        _place("gamma-1", city="Gamma", lat=30.0, lng=30.0),
        _place("gamma-2", city="Gamma", lat=30.001, lng=30.0),
    ])

    def zero_matrix(_hotel, items):
        size = len(items) + 1
        return [[0] * size for _ in range(size)]

    with patch.object(
        scheduler_module,
        "travel_matrix_from_osrm",
        side_effect=zero_matrix,
    ), patch.object(
        scheduler_module,
        "_road_leg_minutes",
        return_value=(900, "estimate"),
    ):
        schedule = solve_multi_city(
            hotel=(10.0, 10.0),
            places=places,
            num_days=4,
            start_date=date(2026, 12, 15),
            lang="en",
        )

    assert schedule is not None
    gamma_days = [day for day in schedule.days if day.base_city == "Gamma"]
    assert len(gamma_days) == 2
    # The long transfer keeps its own day; both Gamma places move to the
    # following day instead of being assigned to the unusable arrival day.
    assert [stop.kind for stop in gamma_days[0].stops] == ["transfer"]
    assert sum(
        stop.kind == "place" for stop in gamma_days[1].stops
    ) == 2
    assert any("extra day allocated" in line for line in schedule.logs)


def test_failed_currency_conversion_keeps_the_plan_alive():
    from unittest.mock import patch

    from agent.tools.budget import calculate_place_cost

    place = {
        "id": "philae",
        "name": "Philae Temple",
        "ticket_price": {
            "foreigner_adult": {"amount": 500, "currency": "EGP"},
        },
    }

    with patch(
        "agent.tools.budget.get_exchange_rate",
        side_effect=TimeoutError("rate service timed out"),
    ):
        result = calculate_place_cost(
            place=place,
            travelers_count=1,
            children_count=0,
            nationality="foreigner",
            target_currency="SAR",
        )

    # G9: a rate-service failure no longer drops the cost. The central
    # conversion falls back to the configured approximate rate (1 SAR = 12.80
    # EGP), keeps the place priced, and marks the quote approximate.
    assert result["total_cost"] == "39.06"
    assert result["price_status"] == "priced"
    assert result["rate_quote"]["source"] == "configured_fallback"
    assert result["rate_quote"]["approximate"] is True
