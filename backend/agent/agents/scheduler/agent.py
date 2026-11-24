from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Any

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

from agent.tools.maps_tools import _get_road_matrix
from agent.tools.places_tools import get_place_by_id, search_places

# average visit time should be added in database

@dataclass
class Place:
    id: str
    lat: float
    lng: float
    visit_min: int
    opens: int = 8 * 60
    closes: int = 24 * 60
    closed_weekdays: tuple[int, ...] = ()
    priority: int = 1
    name: str = ""

    def __post_init__(self) -> None:
        self.visit_min = max(90, int(self.visit_min))


@dataclass
class Stop:
    place_id: str
    arrive: str
    leave: str
    travel_from_prev_min: int
    name: str = ""


@dataclass
class DayPlan:
    day: int
    date: str
    stops: list[Stop] = field(default_factory=list)
    back_at_hotel: str = ""


@dataclass
class Schedule:
    days: list[DayPlan]
    dropped: list[str]


def haversine_matrix(points: list[tuple[float, float]], kmh: float = 25.0) -> list[list[int]]:
    def minutes(a: tuple[float, float], b: tuple[float, float]) -> int:
        if a == b:
            return 0
        r = 6371.0
        p1, p2 = math.radians(a[0]), math.radians(b[0])
        dphi = p2 - p1
        dl = math.radians(b[1] - a[1])
        h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        km = 2 * r * math.asin(math.sqrt(h)) * 1.3
        return int(round(km / kmh * 60))

    return [[minutes(a, b) for b in points] for a in points]


def fmt(minutes: int) -> str:
    minutes = max(0, minutes)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _parse_clock(value: str | None, fallback: int) -> int:
    if not value:
        return fallback
    try:
        parsed = datetime.strptime(str(value), "%H:%M")
        return parsed.hour * 60 + parsed.minute
    except ValueError:
        return fallback


def _place_from_database(
    record: dict,
    priority_value: str | int | None = None,
    visit_min: int | None = None,
) -> Place:
    try:
        latitude = float(record["latitude"])
        longitude = float(record["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Place {record.get('id') or record.get('name')} has invalid coordinates") from exc

    opening_hours = record.get("opening_hours") or {}
    opens = 8 * 60
    closes = 18 * 60
    closed_weekdays: list[int] = []

    day_names = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    for weekday, day_name in enumerate(day_names):
        if not isinstance(opening_hours.get(day_name), dict):
            closed_weekdays.append(weekday)

    if isinstance(opening_hours, dict) and opening_hours:
        concrete = [value for value in opening_hours.values() if isinstance(value, dict)]
        if concrete:
            opens = _parse_clock(concrete[0].get("open"), opens)
            closes = _parse_clock(concrete[0].get("close"), closes)

    priority = 3 if priority_value in ("must_visit", 3) else 2 if priority_value == 2 else 1
    return Place(
        id=str(record["id"]),
        lat=latitude,
        lng=longitude,
        visit_min=max(90, int(visit_min or 90)),
        opens=opens,
        closes=closes,
        closed_weekdays=tuple(closed_weekdays),
        priority=priority,
        name=record.get("name", ""),
    )


def places_from_database(selected_places: Iterable[dict]) -> list[Place]:
    places: list[Place] = []
    seen: set[str] = set()
    for selected in selected_places:
        place_id = str(selected.get("id") or selected.get("place_id") or "")
        if not place_id or place_id in seen:
            continue
        record = get_place_by_id(place_id)
        if record is None:
            raise ValueError(f"Selected place {place_id} is not active in the database")
        seen.add(place_id)
        duration = selected.get("visit_min", selected.get("duration_minutes", 90))
        try:
            visit_min = max(90, int(duration))
        except (TypeError, ValueError):
            visit_min = 90
        places.append(_place_from_database(
            record,
            selected.get("priority", "must_visit" if selected.get("must_visit") else 1),
            visit_min,
        ))
    return places


def travel_matrix_from_osrm(hotel: tuple[float, float], places: list[Place]) -> list[list[int]]:
    points = [{"latitude": hotel[0], "longitude": hotel[1]}]
    points.extend({"latitude": place.lat, "longitude": place.lng} for place in places)
    _, durations = _get_road_matrix(points)

    matrix: list[list[int]] = []
    for row in durations:
        matrix.append([0 if duration is None else max(1, int(math.ceil(duration / 60))) for duration in row])
    return matrix


def solve_schedule(
    hotel: tuple[float, float],
    places: list[Place],
    num_days: int,
    start_date: date,
    day_start: int = 8 * 60,
    travel_matrix: list[list[int]] | None = None,
    time_limit_s: int = 5,
) -> Schedule:
    if num_days < 1:
        raise ValueError("num_days must be at least 1")
    if not places:
        return Schedule(days=[DayPlan(day=i + 1, date=(start_date + timedelta(days=i)).isoformat()) for i in range(num_days)], dropped=[])

    coords = [hotel] + [(place.lat, place.lng) for place in places]
    travel = travel_matrix or travel_matrix_from_osrm(hotel, places)
    if len(travel) != len(coords) or any(len(row) != len(coords) for row in travel):
        raise ValueError("travel_matrix dimensions must match hotel plus places")

    service = [0] + [place.visit_min for place in places]
    day_end = 24 * 60

    manager = pywrapcp.RoutingIndexManager(len(coords), num_days, 0)
    routing = pywrapcp.RoutingModel(manager)

    def travel_cb(from_index: int, to_index: int) -> int:
        return travel[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    cost_index = routing.RegisterTransitCallback(travel_cb)
    routing.SetArcCostEvaluatorOfAllVehicles(cost_index)

    def time_cb(from_index: int, to_index: int) -> int:
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return travel[from_node][to_node] + service[from_node]

    time_index = routing.RegisterTransitCallback(time_cb)
    routing.AddDimension(time_index, 60, 24 * 60, False, "Time")
    time_dimension = routing.GetDimensionOrDie("Time")

    for vehicle in range(num_days):
        time_dimension.CumulVar(routing.Start(vehicle)).SetRange(day_start, day_start)
        time_dimension.CumulVar(routing.End(vehicle)).SetRange(day_start, day_end)

    for node, place in enumerate(places, start=1):
        index = manager.NodeToIndex(node)
        time_dimension.CumulVar(index).SetRange(place.opens, max(place.opens, place.closes - place.visit_min))
        allowed = [day for day in range(num_days) if (start_date + timedelta(days=day)).weekday() not in place.closed_weekdays]
        routing.VehicleVar(index).SetValues([-1] + allowed if allowed else [-1])
        routing.AddDisjunction([index], 10_000 * place.priority)

    time_dimension.SetGlobalSpanCostCoefficient(50)
    parameters = pywrapcp.DefaultRoutingSearchParameters()
    parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    parameters.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    parameters.time_limit.FromSeconds(time_limit_s)

    solution = routing.SolveWithParameters(parameters)
    if solution is None:
        raise RuntimeError("No feasible schedule: reduce places or check opening hours and travel times")

    day_plans: list[DayPlan] = []
    visited_nodes: set[int] = set()

    for vehicle in range(num_days):
        plan = DayPlan(day=vehicle + 1, date=(start_date + timedelta(days=vehicle)).isoformat())
        index = routing.Start(vehicle)
        previous_node = 0

        while not routing.IsEnd(index):
            index = solution.Value(routing.NextVar(index))
            if routing.IsEnd(index):
                break
            node = manager.IndexToNode(index)
            place = places[node - 1]
            arrive = solution.Value(time_dimension.CumulVar(index))
            plan.stops.append(Stop(
                place_id=place.id,
                arrive=fmt(arrive),
                leave=fmt(arrive + place.visit_min),
                travel_from_prev_min=travel[previous_node][node],
                name=place.name,
            ))
            visited_nodes.add(node)
            previous_node = node

        if plan.stops:
            return_time = solution.Value(time_dimension.CumulVar(routing.End(vehicle)))
            plan.back_at_hotel = fmt(min(return_time, day_end))
        day_plans.append(plan)

    dropped = [place.id for node, place in enumerate(places, start=1) if node not in visited_nodes]
    return Schedule(days=day_plans, dropped=dropped)


def solve_from_database(
    hotel: tuple[float, float], selected_places: list[dict], num_days: int,
    start_date: date, day_start: int = 8 * 60,
    time_limit_s: int = 5,
) -> Schedule:
    places = places_from_database(selected_places)
    try:
        matrix = travel_matrix_from_osrm(hotel, places)
    except (ValueError, RuntimeError):
        matrix = haversine_matrix([hotel] + [(place.lat, place.lng) for place in places])
    return solve_schedule(hotel, places, num_days, start_date, day_start, matrix, time_limit_s)


def _resolve_hotel(requirements: dict[str, Any], state: dict[str, Any]) -> tuple[float, float] | None:
    candidates = [
        requirements.get("accommodation_location"),
        requirements.get("starting_point"),
        state.get("starting_point"),
    ]
    for candidate in candidates:
        if isinstance(candidate, dict):
            lat, lng = candidate.get("latitude"), candidate.get("longitude")
            if lat is not None and lng is not None:
                try:
                    return float(lat), float(lng)
                except (TypeError, ValueError):
                    pass
            place_id = candidate.get("id")
            if place_id:
                record = get_place_by_id(str(place_id))
                if record:
                    return float(record["latitude"]), float(record["longitude"])
        elif isinstance(candidate, str) and candidate.strip():
            matches = search_places(name=candidate.strip(), limit=10)
            for match in matches:
                if str(match.get("name", "")).casefold() == candidate.strip().casefold():
                    return float(match["latitude"]), float(match["longitude"])
    return None


def _trip_dates(requirements: dict[str, Any]) -> tuple[int, date]:
    start_value = requirements.get("start_date")
    try:
        start = date.fromisoformat(str(start_value)) if start_value else date.today()
    except ValueError:
        start = date.today()

    duration = requirements.get("duration_days")
    if duration:
        return max(1, int(duration)), start

    end_value = requirements.get("end_date")
    if end_value:
        try:
            end = date.fromisoformat(str(end_value))
            return max(1, (end - start).days + 1), start
        except ValueError:
            pass
    return 1, start



def scheduler_agent(state: dict[str, Any]) -> dict[str, Any]:
    budget_summary = state.get("budget_summary") or {}
    if budget_summary.get("status") == "failed":
        message = budget_summary.get("error") or "The budget plan is unavailable."
        return {"requires_user_input": True, "response": message, "agent_results": {"scheduler": {"status": "needs_budget"}}}

    included = budget_summary.get("included_places") or []
    if not included:
        return {"requires_user_input": True, "response": "I need budget-approved places before I can create the schedule.", "agent_results": {"scheduler": {"status": "needs_places"}}}

    requirements = state.get("trip_requirements") or {}
    hotel = _resolve_hotel(requirements, state)
    if hotel is None:
        return {"requires_user_input": True, "response": "I need an accommodation location or starting point with coordinates before I can create the schedule.", "agent_results": {"scheduler": {"status": "needs_starting_point"}}}

    num_days, start_date = _trip_dates(requirements)
    selected_places = [
        {
            "id": place.get("place_id"),
            "priority": place.get("priority", "must_visit"),
            "visit_min": place.get("visit_min", place.get("duration_minutes", 90)),
        }
        for place in included
    ]

    try:
        schedule = solve_from_database(hotel=hotel, selected_places=selected_places, num_days=num_days, start_date=start_date)
    except (ValueError, RuntimeError) as exc:
        return {"requires_user_input": False, "errors": [*(state.get("errors") or []), {"agent": "scheduler", "message": str(exc)}], "response": f"I couldn't create the schedule: {exc}", "agent_results": {"scheduler": {"status": "error", "message": str(exc)}}}

    plan = {
        "hotel": {"latitude": hotel[0], "longitude": hotel[1]},
        "days": [
            {
                "day": day.day,
                "date": day.date,
                "stops": [
                    {"place_id": stop.place_id, "name": stop.name, "arrive": stop.arrive, "leave": stop.leave, "travel_from_prev_min": stop.travel_from_prev_min}
                    for stop in day.stops
                ],
                "back_at_hotel": day.back_at_hotel,
            }
            for day in schedule.days
        ]
    }

    if schedule.dropped:
        dropped_ids = set(schedule.dropped)
        must_visit = {
            str(place.get("place_id") or place.get("id"))
            for place in included
            if place.get("priority", "must_visit") in ("must_visit", 3)
        }
        dropped_must_visit = dropped_ids & must_visit

        if dropped_must_visit:
            place_names = {
                str(place.get("place_id") or place.get("id")): place.get("place_name") or place.get("name")
                for place in included
            }
            names = ", ".join(
                str(place_names.get(place_id) or place_id)
                for place_id in schedule.dropped
                if place_id in dropped_must_visit
            )
            return {
                "requires_user_input": True,
                "retry_budget": False,
                "budget_retries": 0,

                "response": (
                    f"I couldn't fit these places into the schedule: {names}. "
                    "Please remove or reconsider one or more must-visit places, or adjust the trip dates."
                ),
                "agent_results": {
                    "scheduler": {
                        "status": "failed",
                        "dropped_place_ids": list(dropped_must_visit),
                    },
                },
            }
        dropped_optional = dropped_ids - must_visit
        budget_retries = max(0, int(state.get("budget_retries") or 0))
        if budget_retries >= 2:
            trip_place_ids = {
                str(stop.get("place_id"))
                for day in plan["days"]
                for stop in day["stops"]
                if stop.get("place_id")
            }
            trip_selected_places = [
                {
                    "id": place.get("place_id") or place.get("id"),
                    "priority": place.get("priority", "must_visit"),
                    "visit_min": place.get("visit_min", place.get("duration_minutes", 90)),
                }
                for place in included
                if str(place.get("place_id") or place.get("id")) in trip_place_ids
            ]
            return {
                "selected_places": trip_selected_places,
                "requires_user_input": False,
                "retry_budget": True,
                "budget_retries": budget_retries + 1,
                "agent_results": {
                    "scheduler": {
                        "status": "failed",
                        "dropped_place_ids": list(dropped_optional),
                    },
                },
            }

        remaining_selected_places = [
            place
            for place in (state.get("selected_places") or [])
            if str(place.get("id") or place.get("place_id") or "") not in dropped_optional
        ]
        return {
            "selected_places": remaining_selected_places,
            "requires_user_input": False,
            "retry_budget": True,
            "budget_retries": budget_retries + 1,
            "agent_results": {
                "scheduler": {
                    "status": "failed",
                    "dropped_place_ids": list(dropped_optional),
                },
            },
        }

    return {
        "trip_plan": plan,
        "retry_budget": False,
        "budget_retries": 0,
        "requires_user_input": False,

        "agent_results": {"scheduler": {"status": "success"}},
    }


def create_scheduler_agent():
    """Create a scheduler node compatible with the project's state-based agents."""
    return scheduler_agent



__all__ = ["Place", "Stop", "DayPlan", "Schedule", "haversine_matrix", "solve_schedule", "solve_from_database", "scheduler_agent", "create_scheduler_agent"]
