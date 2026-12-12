"""Multi-base scheduling: distant cities get their own hotel base."""

import os
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.scheduler import agent as scheduler_module  # noqa: E402
from agent.agents.scheduler.agent import Place, solve_multi_city  # noqa: E402


def _place(index, city, latitude, longitude):
    return Place(
        id=f"p{index}",
        lat=latitude,
        lng=longitude,
        visit_min=60,
        name=f"{city} {index}",
        city=city,
    )


def _zero_matrix(hotel, places):  # noqa: ARG001
    size = len(places) + 1
    return [[0] * size for _ in range(size)]


def test_a_distant_second_city_gets_its_own_base_day():
    places = [
        _place(1, "Luxor", 25.7188, 32.6573),
        _place(2, "Luxor", 25.6995, 32.6391),
        _place(3, "Luxor", 25.7402, 32.6014),
        _place(4, "Aswan", 24.0258, 32.8844),
        _place(5, "Aswan", 23.9706, 32.8775),
        _place(6, "Aswan", 24.0911, 32.8892),
    ]

    with patch.object(
        scheduler_module, "travel_matrix_from_osrm", side_effect=_zero_matrix
    ), patch.object(
        scheduler_module, "_road_leg_minutes", return_value=(185, "osrm")
    ):
        schedule = solve_multi_city(
            hotel=(25.6872, 32.6396),
            places=places,
            num_days=2,
            start_date=date(2026, 12, 15),
            lang="en",
        )

    assert schedule is not None
    assert [day.base_city for day in schedule.days] == ["Luxor", "Aswan"]
    assert schedule.days[0].stops
    assert schedule.days[1].stops
    # The drive from Luxor is included in the first Aswan day. The curated
    # Luxor–Aswan estimate (200 min) is used and labelled as an estimate.
    assert schedule.days[1].stops[0].travel_from_prev_min == 200
    assert schedule.days[1].stops[0].kind == "transfer"
    assert schedule.days[1].stops[0].travel_source == "estimate"
    assert any("changes the base city" in warning for warning in schedule.warnings)


def test_overnight_transfer_stays_inside_one_day_and_has_no_overlap():
    places = [
        _place(1, "Aswan", 24.0258, 32.8844),
        _place(2, "Aswan", 23.9706, 32.8775),
        _place(3, "Sharm El-Sheikh", 27.9158, 34.3300),
        _place(4, "Sharm El-Sheikh", 27.7300, 34.2500),
    ]

    with patch.object(
        scheduler_module, "travel_matrix_from_osrm", side_effect=_zero_matrix
    ), patch.object(
        # 18.6 hours: 08:00 + 1116 min would end at 26:36, an invalid clock.
        scheduler_module, "_road_leg_minutes", return_value=(1116, "osrm")
    ):
        schedule = solve_multi_city(
            hotel=(24.0258, 32.8844),
            places=places,
            num_days=2,
            start_date=date(2026, 12, 15),
            lang="en",
        )

    assert schedule is not None
    transfer_day = schedule.days[1]
    transfer = transfer_day.stops[0]
    assert transfer.kind == "transfer"
    assert transfer.arrive == "05:24"
    assert transfer.leave == "24:00"
    assert transfer.travel_from_prev_min == 1116
    # The drive consumes the whole arrival day, so no visit can start on top
    # of it; the places are reported as dropped instead of overlapping.
    assert all(stop.kind == "transfer" for stop in transfer_day.stops)
    assert schedule.dropped
    assert not any(
        stop.arrive < previous.leave
        for previous, stop in zip(transfer_day.stops, transfer_day.stops[1:])
    )


def test_one_city_keeps_the_single_base_scheduler():
    places = [
        _place(1, "Luxor", 25.7188, 32.6573),
        _place(2, "Luxor", 25.6995, 32.6391),
    ]

    assert solve_multi_city(
        hotel=(25.6872, 32.6396),
        places=places,
        num_days=1,
        start_date=date(2026, 12, 15),
    ) is None
