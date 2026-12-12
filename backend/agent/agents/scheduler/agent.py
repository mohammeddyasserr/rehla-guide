from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from agent.i18n import localize_city, state_language, t
from agent.tools.activities import Activity, activities_for_cities
from agent.tools.city_registry import city_base_ids, min_days_for_base
from agent.tools.itinerary_planning import (
    allocate_days,
    cluster_cities,
    haversine_km,
    median_point,
    nearest_order,
)
from agent.tools.maps_tools import _get_road_matrix
from agent.tools.place_areas import sub_area_for
from agent.tools.place_importance import weighted_count
from agent.tools.places_tools import get_place_by_id
from agent.tools.planner_config import get_planner_config
from agent.tools.travel_table import lookup_city_pair

_KNOWN_HOURS_STATUSES = {"derived", "parsed", "verified"}
_MAJOR_VISIT_KEYWORDS = (
    "temple",
    "museum",
    "pyramid",
    "citadel",
    "monastery",
    "mosque",
)
_SLOT_ORDER = {
    "sunrise": 0,
    "morning": 0,
    "place": 1,
    "any": 2,
    "sunset": 3,
    "evening": 4,
}

# Real clock windows for activity slots. The old code carved the last two or
# three hours off the sightseeing window, which rendered an evening show at
# 16:00 and a sunset sail at 15:00. These are fixed clock bands, keyed only by
# the data field time_of_day.
_ACTIVITY_CLOCK_WINDOWS = {
    "sunrise": (4 * 60 + 30, 13 * 60 + 30),
    "morning": (6 * 60, 12 * 60),
    "afternoon": (12 * 60, 16 * 60 + 30),
    "sunset": (16 * 60 + 30, 18 * 60 + 45),
    "evening": (18 * 60 + 30, 22 * 60 + 30),
}


@dataclass
class Place:
    id: str
    lat: float
    lng: float
    visit_min: int
    opens: int = 8 * 60
    closes: int = 24 * 60
    # Only populated when the hours are known: a weekday is "closed" only if
    # the source explicitly says so. Unknown hours never mean closed.
    closed_weekdays: tuple[int, ...] = ()
    priority: int = 1
    name: str = ""
    # weekday index -> (open_minute, close_minute)
    opening_windows: dict[int, tuple[int, int]] = field(default_factory=dict)
    hours_status: str = "unknown"
    duration_source: str = "dataset"
    city: str = ""
    sub_area: str | None = None
    kind: str = "place"
    optional: bool = False
    price: float | None = None
    currency: str | None = None
    notes: str | None = None
    notes_ar: str | None = None
    activity_id: str | None = None
    linked_place_keyword: str | None = None
    slot: str = "place"
    importance: int = 3
    must_see: bool = False

    def __post_init__(self) -> None:
        # Preserve the real visit duration. A short visit is a fact, not an
        # error to be rounded up. Major sites get a sensible minimum instead.
        self.visit_min = max(1, int(self.visit_min))


@dataclass
class Stop:
    place_id: str
    arrive: str
    leave: str
    travel_from_prev_min: int | None
    name: str = ""
    visit_duration: int = 0
    opening_status: str = "unknown"
    travel_source: str = "unknown"
    warnings: list[str] = field(default_factory=list)
    kind: str = "place"
    optional: bool = False
    price: float | None = None
    currency: str | None = None
    notes: str | None = None
    notes_ar: str | None = None
    city: str = ""


@dataclass
class DayPlan:
    day: int
    date: str
    stops: list[Stop] = field(default_factory=list)
    back_at_hotel: str = ""
    warnings: list[str] = field(default_factory=list)
    base_city: str = ""
    start_time: str = ""
    end_time: str = ""
    lunch: str = ""
    item_count: int = 0
    window_start: str = ""
    window_end: str = ""
    travel_day: bool = False


@dataclass
class Schedule:
    days: list[DayPlan]
    dropped: list[str]
    travel_source: str = "osrm"
    warnings: list[str] = field(default_factory=list)
    dropped_reasons: dict[str, str] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)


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
    minutes = max(0, int(minutes))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _parse_clock(value: str | None, fallback: int) -> int:
    if not value:
        return fallback
    # A long incoming transfer may be described as "26:35" (08:00 + 18.6 h).
    # `strptime("%H:%M")` rejects hour 24+, which used to fall back to the day
    # start and let visits overlap the whole transfer. Parse the minute count
    # directly so extended clocks stay comparable; display code keeps them
    # inside one calendar day.
    match = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(value))
    if not match:
        return fallback
    return int(match.group(1)) * 60 + int(match.group(2))


def _is_major_site(record: dict) -> bool:
    name = str(record.get("name") or "").casefold()
    if any(keyword in name for keyword in _MAJOR_VISIT_KEYWORDS):
        return True
    category = record.get("category")
    if isinstance(category, dict):
        main = str(category.get("main") or "").casefold()
        return main in {"museum", "historical"}
    return False


def _place_from_database(
    record: dict,
    priority_value: str | int | None = None,
    visit_min: int | None = None,
    lang: str = "en",
) -> Place:
    try:
        latitude = float(record["latitude"])
        longitude = float(record["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Place {record.get('id') or record.get('name')} has invalid coordinates") from exc

    opening_hours = record.get("opening_hours") or {}
    if not isinstance(opening_hours, dict):
        opening_hours = {}

    hours_status = str(record.get("hours_status") or "unknown").casefold()
    hours_known = hours_status in _KNOWN_HOURS_STATUSES and bool(opening_hours)

    day_names = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    windows: dict[int, tuple[int, int]] = {}
    closed_weekdays: list[int] = []

    for weekday, day_name in enumerate(day_names):
        value = opening_hours.get(day_name)
        if isinstance(value, dict):
            opens = _parse_clock(value.get("open"), 8 * 60)
            closes = _parse_clock(value.get("close"), 18 * 60)
            if closes <= opens:
                closes = 24 * 60
            windows[weekday] = (opens, closes)
        elif hours_known:
            # Hours are known for this place and the weekday is absent, so it
            # is genuinely closed. For unknown/conditional hours an absent day
            # is *not* evidence of closure.
            closed_weekdays.append(weekday)

    if windows:
        opens = min(window[0] for window in windows.values())
        closes = max(window[1] for window in windows.values())
    else:
        # Unknown hours: keep a wide window. The scheduler must not infer that
        # the place is closed, and the output is labelled "unknown".
        opens = 8 * 60
        closes = 24 * 60

    raw_duration = visit_min if visit_min is not None else record.get("average_visit")
    duration_source = "dataset"
    try:
        duration = int(raw_duration) if raw_duration is not None else None
    except (TypeError, ValueError):
        duration = None
    if duration is None or duration <= 0:
        duration = 60
        duration_source = "default"
    else:
        duration_source = "selected" if visit_min is not None else "dataset"

    config = get_planner_config()
    if duration_source != "selected" and _is_major_site(record):
        if duration < config.min_major_visit_min:
            duration = config.min_major_visit_min
            duration_source = "minimum_applied"

    priority = 3 if priority_value in ("must_visit", 3) else 2 if priority_value == 2 else 1
    # The plan text and its warnings are shown to the traveller, so an Arabic
    # reply uses the stored Arabic name when one exists.
    name = record.get("name", "")
    if lang == "ar" and record.get("name_ar"):
        name = record["name_ar"]
    return Place(
        id=str(record["id"]),
        lat=latitude,
        lng=longitude,
        visit_min=duration,
        opens=opens,
        closes=closes,
        closed_weekdays=tuple(closed_weekdays),
        priority=priority,
        name=name,
        opening_windows=windows,
        hours_status=hours_status,
        duration_source=duration_source,
        city=str(record.get("city") or ""),
        importance=int(record.get("importance") or 3),
        must_see=bool(record.get("must_see")),
        sub_area=sub_area_for(
            record.get("city"),
            record.get("external_id"),
            record.get("name"),
            record.get("metadata") if isinstance(record.get("metadata"), dict) else record,
        ),
    )


def places_from_database(selected_places: Iterable[dict], lang: str = "en") -> list[Place]:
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
        duration = selected.get(
            "visit_min",
            selected.get("duration_minutes", record.get("average_visit")),
        )
        try:
            visit_min = int(duration) if duration is not None else None
        except (TypeError, ValueError):
            visit_min = None
        places.append(_place_from_database(
            record,
            selected.get("priority", "must_visit" if selected.get("must_visit") else 1),
            visit_min,
            lang=lang,
        ))
    return places


def travel_matrix_from_osrm(
    hotel: tuple[float, float], places: list[Place]
) -> list[list[int | None]]:
    """Road travel minutes from OSRM. ``None`` means OSRM had no route."""
    points = [{"latitude": hotel[0], "longitude": hotel[1]}]
    points.extend({"latitude": place.lat, "longitude": place.lng} for place in places)
    _, durations = _get_road_matrix(points)

    matrix: list[list[int | None]] = []
    for row in durations:
        matrix.append([
            None if duration is None else max(1, int(math.ceil(duration / 60)))
            for duration in row
        ])
    return matrix


# Used only for an unknown leg: an honest warning is produced, never a made-up
# duration. The value is a solver-order penalty, not a reported travel time.
_UNKNOWN_TRAVEL_PENALTY = 60


def _road_leg_minutes(
    origin: tuple[float, float],
    destination: tuple[float, float],
) -> tuple[int, str]:
    try:
        _, durations = _get_road_matrix([
            {"latitude": origin[0], "longitude": origin[1]},
            {"latitude": destination[0], "longitude": destination[1]},
        ])
        value = durations[0][1]
        if value is not None:
            return max(1, int(math.ceil(value / 60))), "osrm"
    except (ValueError, RuntimeError):
        pass
    # This helper is only used for inter-city legs, not for legs inside one
    # city (those use haversine_matrix at urban speed). A 25 km/h intercity
    # estimate turned Cairo -> Aswan into a 36-hour "transfer" and produced
    # impossible clock times; a highway average keeps long legs plausible.
    kilometres = haversine_km(origin, destination) * 1.3
    return max(1, int(round(kilometres / 80.0 * 60))), "curated_estimate"


def _travel_between_cities(
    origin_city: str,
    destination_city: str,
    origin: tuple[float, float],
    destination: tuple[float, float],
) -> tuple[int, str, str]:
    """Minutes, source, and label for an inter-city leg.

    A curated table row wins (it carries its own source/label). Otherwise OSRM
    is asked, then a straight-line estimate is used and labelled as such.
    """
    leg = lookup_city_pair(origin_city, destination_city)
    if leg is not None:
        return leg.duration_min, leg.source, leg.label
    minutes, source = _road_leg_minutes(origin, destination)
    label = "measured" if source == "osrm" else "estimate"
    return minutes, source, label


def _matrix_for_base(
    base: tuple[float, float],
    places: list[Place],
) -> tuple[list[list[int | None]], str]:
    try:
        matrix = travel_matrix_from_osrm(base, places)
        return matrix, "osrm"
    except (ValueError, RuntimeError):
        return haversine_matrix([base] + [(place.lat, place.lng) for place in places]), "curated_estimate"


def _nearest_places(places: list[Place], start: tuple[float, float]) -> list[Place]:
    remaining = sorted(places, key=lambda place: (-place.priority, place.id))
    ordered: list[Place] = []
    current = start
    while remaining:
        nxt = min(
            remaining,
            key=lambda place: (
                haversine_km(current, (place.lat, place.lng)),
                -place.priority,
                place.id,
            ),
        )
        ordered.append(nxt)
        remaining.remove(nxt)
        current = (nxt.lat, nxt.lng)
    return ordered


def _sub_area_groups(places: list[Place]) -> list[list[Place]]:
    groups: dict[str, list[Place]] = {}
    order: list[str] = []
    for place in places:
        key = str(place.sub_area or "")
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(place)
    return [groups[key] for key in order]


def _assign_places(
    places: list[Place],
    num_days: int,
    hotel: tuple[float, float],
) -> list[list[Place]]:
    """Split places across days while keeping one sub-area together when possible."""
    config = get_planner_config()
    day_items: list[list[Place]] = [[] for _ in range(num_days)]
    if not places:
        return day_items

    total = len(places)
    target = max(1, math.ceil(total / num_days))
    groups = _sub_area_groups(places)
    groups.sort(key=lambda group: (-len(group), places.index(group[0])))

    if len(groups) >= num_days:
        # There is at least one area per day, so every area can stay intact.
        # Splitting a walkable area across days is exactly the D6 defect
        # (Islamic Cairo spread over days 2 and 3); when the whole area does
        # not fit in a day, the day builder drops the excess and names it in a
        # warning instead of bouncing the traveller between areas.
        for group in groups:
            ordered = _nearest_places(group, hotel)
            day = min(range(num_days), key=lambda index: (len(day_items[index]), index))
            day_items[day].extend(ordered)
        # When the trip has no spare places, keeping every area intact can
        # leave one day with a single visit while another has three. Meeting
        # the daily minimum is more important in that exact case; with any
        # slack, area integrity still wins.
        if total <= config.min_items_per_day * num_days:
            while True:
                low = min(range(num_days), key=lambda index: (len(day_items[index]), index))
                high = max(range(num_days), key=lambda index: (len(day_items[index]), -index))
                if len(day_items[low]) >= config.min_items_per_day:
                    break
                if len(day_items[high]) - len(day_items[low]) < 2:
                    break
                day_items[low].append(day_items[high].pop())
        return [_order_day_items(items, hotel) for items in day_items]

    for group in groups:
        ordered = _nearest_places(group, hotel)
        if num_days == 1:
            day_items[0].extend(ordered)
            continue
        if len(ordered) <= target:
            day = min(range(num_days), key=lambda index: (len(day_items[index]), index))
            day_items[day].extend(ordered)
            continue
        chunk_size = max(1, math.ceil(len(ordered) / num_days))
        for offset in range(0, len(ordered), chunk_size):
            chunk = ordered[offset:offset + chunk_size]
            day = min(range(num_days), key=lambda index: (len(day_items[index]), index))
            day_items[day].extend(chunk)

    # Rebalance thin days instead of leaving one day with a single stop while
    # another day holds four.
    while True:
        low = min(range(num_days), key=lambda index: (len(day_items[index]), index))
        high = max(range(num_days), key=lambda index: (len(day_items[index]), -index))
        if len(day_items[low]) >= config.min_items_per_day:
            break
        if len(day_items[high]) - len(day_items[low]) < 2:
            break
        day_items[low].append(day_items[high].pop())

    return [_order_day_items(items, hotel) for items in day_items]


def _order_day_items(items: list[Place], hotel: tuple[float, float]) -> list[Place]:
    """Sub-area first, then a short nearest-neighbour route inside each area."""
    ordered: list[Place] = []
    for group in _sub_area_groups(items):
        ordered.extend(_nearest_places(group, hotel))
    return ordered


def _activity_window(activity: Place, window_start: int, window_end: int) -> tuple[int, int]:
    slot = str(activity.slot or "any").casefold()
    if slot in _ACTIVITY_CLOCK_WINDOWS:
        return _ACTIVITY_CLOCK_WINDOWS[slot]
    return window_start, window_end


def _slot_order(item: Place) -> int:
    if item.kind == "activity":
        return _SLOT_ORDER.get(item.slot, 2)
    return _SLOT_ORDER["place"]


def _build_day(
    day_index: int,
    day_date: date,
    items: list[Place],
    places: list[Place],
    matrix: list[list[int | None]],
    hotel: tuple[float, float],
    lang: str,
    travel_source: str,
    window_start: int,
    window_end: int,
    prefix: list[Stop] | None = None,
    logs: list[str] | None = None,
    cursor_start: int | None = None,
    allow_lunch: bool = True,
) -> DayPlan:
    config = get_planner_config()
    day = DayPlan(
        day=day_index + 1,
        date=day_date.isoformat(),
        window_start=fmt(window_start),
        window_end=fmt(window_end),
    )
    if prefix:
        day.stops.extend(prefix)

    index_by_id = {place.id: index for index, place in enumerate(places, start=1)}
    ordered = sorted(items, key=lambda item: (_slot_order(item), item.id))
    # Within a slot, keep sub-area groups contiguous.
    ordered = [
        item
        for slot in sorted({_slot_order(item) for item in ordered})
        for group in _sub_area_groups([item for item in ordered if _slot_order(item) == slot])
        for item in _nearest_places(group, hotel)
    ]

    # The visible day window always stays the configured one (for example
    # 08:00-18:00). When the day opens with a transfer, visits can only start
    # once that transfer reaches the new base, so the cursor moves forward
    # without shrinking the window shown to the traveller.
    cursor = window_start if cursor_start is None else max(window_start, cursor_start)
    if prefix:
        cursor = max(cursor, _parse_clock(prefix[-1].leave, window_start))

    previous_place_index = 0
    lunch_added = False
    visit_count = 0
    last_visit_leave: int | None = None
    need_lunch = allow_lunch and len(ordered) >= 2

    for position, item in enumerate(ordered):
        activity = item.kind == "activity"
        travel_minutes = 0 if activity else matrix[previous_place_index][index_by_id[item.id]]
        left_window = False
        if travel_minutes is None:
            travel_minutes = None
            leg_source = "unknown"
            earliest = cursor
            warning = t(lang, "plan_unknown_leg", name=item.name or item.id)
            day.warnings.append(warning)
        else:
            leg_source = "activity" if activity else travel_source
            earliest = cursor + int(travel_minutes)

        if activity:
            # Activities have their own real clock window derived from the
            # data's time_of_day; an evening show may legitimately end after
            # the sightseeing window.
            opens, closes = _activity_window(item, window_start, window_end)
            window = (opens, closes)
        else:
            weekday = day_date.weekday()
            window = item.opening_windows.get(weekday)

        # Decide lunch BEFORE the visit it precedes. Lunch is only inserted
        # between visits (the current visit follows it), never after the last
        # visit, and only when it sits inside the 12:00-14:30 lunch band.
        lunch_block: tuple[int, int, int] | None = None
        if need_lunch and not lunch_added and earliest >= 12 * 60:
            lunch_start = max(cursor, 12 * 60)
            lunch_end = lunch_start + config.lunch_min
            travel_after = int(travel_minutes) if travel_minutes is not None else 0
            if lunch_start <= 14 * 60 + 30:
                lunch_block = (lunch_start, lunch_end, lunch_end + travel_after)

        arrive = earliest if lunch_block is None else lunch_block[2]
        if window is None:
            opening_status = "unknown"
            day.warnings.append(t(lang, "plan_hours_unknown", name=item.name or item.id))
        else:
            if arrive < window[0]:
                arrive = window[0]
            if arrive + item.visit_min > window[1]:
                opening_status = "outside_hours"
                if activity and item.optional:
                    # An optional experience is simply left out when it does
                    # not fit its own window.
                    continue
                left_window = True
                day.warnings.append(
                    t(lang, "plan_outside_hours", name=item.name or item.id)
                )
                opening_status = "outside_hours"
            else:
                opening_status = "open"

        leave = arrive + item.visit_min
        # An activity's own window can extend past the sightseeing window.
        hard_end = max(window_end, window[1]) if activity and window else window_end
        if leave > hard_end:
            if activity and item.optional:
                continue
            day.warnings.append(t(lang, "plan_past_window", name=item.name or item.id))
            if not activity:
                # The place is reported as dropped by the caller via reasons.
                left_window = True
            else:
                continue

        if left_window:
            continue

        # The visit fits, so commit the lunch block that was reserved for it.
        if lunch_block is not None:
            lunch_start, lunch_end, lunch_arrive = lunch_block
            day.stops.append(Stop(
                place_id=f"lunch:{day.day}",
                arrive=fmt(lunch_start),
                leave=fmt(lunch_end),
                travel_from_prev_min=None,
                name=t(lang, "plan_lunch_break"),
                kind="lunch",
            ))
            day.lunch = f"{fmt(lunch_start)}–{fmt(lunch_end)}"
            cursor = lunch_arrive
            arrive = max(arrive, lunch_arrive)
            leave = arrive + item.visit_min
            lunch_added = True

        stop_warnings: list[str] = []
        # A raised minimum or a neutral default is a data-quality note for the
        # logs, not something to show the traveller in the plan.
        if item.duration_source == "minimum_applied":
            (logs if logs is not None else []).append(
                t(lang, "plan_minimum_duration", name=item.name, minutes=item.visit_min)
            )
        if item.duration_source == "default":
            (logs if logs is not None else []).append(
                t(lang, "plan_default_duration", name=item.name)
            )

        day.stops.append(Stop(
            place_id=item.id,
            arrive=fmt(arrive),
            leave=fmt(leave),
            travel_from_prev_min=travel_minutes,
            name=item.name,
            visit_duration=item.visit_min,
            opening_status=opening_status,
            travel_source=leg_source,
            warnings=stop_warnings,
            kind=item.kind,
            optional=item.optional,
            price=item.price,
            currency=item.currency,
            notes=item.notes,
            notes_ar=item.notes_ar,
            city=item.city,
        ))
        if not activity:
            previous_place_index = index_by_id[item.id]
        visit_count += 1
        last_visit_leave = leave
        cursor = max(cursor, leave)

    day.item_count = visit_count
    visits = [stop for stop in day.stops if stop.kind in {"place", "activity"}]
    if visits:
        day.start_time = visits[0].arrive
        # The day ends when the last real visit ends. Lunch is never a trailing
        # block, so it can never extend the shown end time.
        day.end_time = visits[-1].leave
    elif prefix:
        day.start_time = prefix[0].arrive
        day.end_time = prefix[-1].leave
        # A transfer-only day is a travel day and must say so explicitly.
        day.travel_day = True

    last_visit = next(
        (stop for stop in reversed(day.stops) if stop.kind in {"place", "activity"}),
        None,
    )
    if last_visit is not None:
        if last_visit.kind == "activity":
            last_index = 0
        else:
            last_index = index_by_id.get(last_visit.place_id, 0)
        back_leg = matrix[last_index][0]
        if back_leg is None:
            day.warnings.append(t(lang, "plan_return_unknown"))
        else:
            day.back_at_hotel = fmt(min(
                _parse_clock(last_visit.leave, window_end) + int(back_leg),
                24 * 60,
            ))
    elif prefix:
        # A transfer-only day ends when the traveller reaches the new base.
        day.back_at_hotel = fmt(_parse_clock(prefix[-1].leave, window_end))
    else:
        day.warnings.append(t(lang, "plan_free_day"))

    return day


def solve_schedule(
    hotel: tuple[float, float],
    places: list[Place],
    num_days: int,
    start_date: date,
    day_start: int | None = None,
    travel_matrix: list[list[int | None]] | None = None,
    time_limit_s: int = 5,
    travel_source: str = "osrm",
    first_day_start: int | None = None,
    activities: list[Activity] | None = None,
    lang: str = "en",
    travel_only_first_day: bool = False,
) -> Schedule:
    """Deterministic day planner with a configurable window and lunch break."""
    del time_limit_s  # kept in the signature for backward compatibility
    config = get_planner_config()
    day_start = config.day_start_min if day_start is None else day_start
    window_end = config.day_end_min
    if num_days < 1:
        raise ValueError("num_days must be at least 1")
    if not places:
        return Schedule(
            days=[
                DayPlan(
                    day=i + 1,
                    date=(start_date + timedelta(days=i)).isoformat(),
                    window_start=fmt(day_start),
                    window_end=fmt(window_end),
                )
                for i in range(num_days)
            ],
            dropped=[],
            travel_source=travel_source,
        )

    coords = [hotel] + [(place.lat, place.lng) for place in places]
    raw_travel = travel_matrix if travel_matrix is not None else travel_matrix_from_osrm(hotel, places)
    if len(raw_travel) != len(coords) or any(len(row) != len(coords) for row in raw_travel):
        raise ValueError("travel_matrix dimensions must match hotel plus places")

    if travel_only_first_day and num_days > 1:
        # The incoming transfer consumes the arrival day. Keep it in the
        # itinerary as a travel day, but distribute every place across the
        # remaining days so nothing is lost to an unusable day.
        assignment = [[]] + _assign_places(places, num_days - 1, hotel)
    else:
        assignment = _assign_places(places, num_days, hotel)
    city_names = [place.city for place in places if place.city]
    activity_pool = activities if activities is not None else activities_for_cities(city_names)
    used_activities: set[str] = set()
    day_plans: list[DayPlan] = []
    dropped_reasons: dict[str, str] = {}
    logs: list[str] = []

    place_names = {place.id: place.name for place in places}
    candidates = {
        city.casefold(): [
            activity for activity in activity_pool
            if activity.city.casefold() == city.casefold()
        ]
        for city in city_names
    }

    for index, day_places in enumerate(assignment):
        day_date = start_date + timedelta(days=index)
        items = list(day_places)

        # Activities are added after places: an optional one is silently
        # skipped when the day has no room, so it never displaces a place.
        for activity in _activities_for_day(
            day_places,
            day_date,
            candidates,
            used_activities,
            place_names,
            max_optional=1 if len(day_places) >= 2 else 2,
        ):
            items.append(_activity_as_place(activity, hotel, lang))
            used_activities.add(activity.id)

        cursor_start = None
        if index == 0 and first_day_start is not None:
            cursor_start = max(day_start, first_day_start)

        day_logs: list[str] = []
        day = _build_day(
            day_index=index,
            day_date=day_date,
            items=items,
            places=places,
            matrix=raw_travel,
            hotel=hotel,
            lang=lang,
            travel_source=travel_source,
            window_start=day_start,
            window_end=window_end,
            logs=day_logs,
            cursor_start=cursor_start,
        )
        if day.lunch and day.item_count < config.min_items_per_day:
            # Lunch was reserved for a second visit that did not fit. Retry
            # without it: the break was consuming the time the visit needed,
            # and a lonely lunch on a one-visit day is not a valid schedule.
            retry_logs: list[str] = []
            retry = _build_day(
                day_index=index,
                day_date=day_date,
                items=items,
                places=places,
                matrix=raw_travel,
                hotel=hotel,
                lang=lang,
                travel_source=travel_source,
                window_start=day_start,
                window_end=window_end,
                logs=retry_logs,
                cursor_start=cursor_start,
                allow_lunch=False,
            )
            if retry.item_count >= day.item_count:
                day = retry
                day_logs = retry_logs
        logs.extend(day_logs)
        built_ids = {
            stop.place_id for stop in day.stops if stop.kind == "place"
        }
        for place in day_places:
            if place.id not in built_ids:
                dropped_reasons[place.id] = t(lang, "plan_dropped_window")
        day_plans.append(day)

    dropped = [place.id for place in places if place.id in dropped_reasons]
    # Dropped-place reasons are summarised once by the plan builder, which has
    # the final place names and the full trip. Emitting them here as well would
    # duplicate the note in the short user-facing warning list.
    warnings: list[str] = []
    for day in day_plans:
        warnings.extend(day.warnings)

    return Schedule(
        days=day_plans,
        dropped=dropped,
        travel_source=travel_source,
        warnings=list(dict.fromkeys(warnings)),
        dropped_reasons=dropped_reasons,
        logs=logs,
    )


def _activities_for_day(
    day_places: list[Place],
    day_date: date,
    candidates: dict[str, list[Activity]],
    used: set[str],
    place_names: dict[str, str],
    max_optional: int,
) -> list[Activity]:
    del day_date
    city = next((place.city for place in day_places if place.city), None)
    if not city:
        return []
    available = candidates.get(city.casefold(), [])
    selected_names = " ".join(place_names.values()).casefold()
    chosen: list[Activity] = []
    optional_count = 0
    for activity in sorted(available, key=lambda item: (item.optional, item.time_of_day, item.id)):
        if activity.id in used:
            continue
        keyword = (activity.linked_place_keyword or "").casefold()
        if keyword and keyword in selected_names:
            continue
        if activity.kind == "excursion" and len(day_places) >= 2:
            continue
        if activity.optional:
            if optional_count >= max_optional:
                continue
            optional_count += 1
        chosen.append(activity)
    return chosen


def _activity_as_place(
    activity: Activity,
    hotel: tuple[float, float],
    lang: str,
) -> Place:
    return Place(
        id=f"activity:{activity.id}",
        lat=hotel[0],
        lng=hotel[1],
        visit_min=activity.duration_min,
        priority=1,
        name=activity.display_name(lang),
        city=activity.city,
        sub_area=activity.sub_area,
        kind="activity",
        optional=activity.optional,
        price=activity.price,
        currency=activity.currency,
        notes=activity.notes,
        notes_ar=activity.notes_ar,
        activity_id=activity.id,
        linked_place_keyword=activity.linked_place_keyword,
        slot=activity.time_of_day,
        duration_source="activity",
    )


def _clusters_from_places(places: list[Place]) -> list[dict[str, Any]]:
    """Group places into travel bases (shared profiles, then proximity)."""
    by_city: dict[str, list[Place]] = {}
    for place in places:
        city = place.city or "Other"
        by_city.setdefault(city, []).append(place)
    if not by_city:
        return []

    city_order = sorted(
        by_city,
        key=lambda city: (-len(by_city[city]), list(by_city).index(city)),
    )
    centers = {
        city: median_point([(place.lat, place.lng) for place in by_city[city]])
        for city in city_order
    }
    clusters = []
    for cities in cluster_cities(
        {city: centers[city] for city in city_order},
        bases=city_base_ids(city_order),
    ):
        clustered_places = [place for city in cities for place in by_city[city]]
        clusters.append({
            "cities": cities,
            "places": clustered_places,
            "center": median_point([centers[city] for city in cities]),
        })
    return clusters


def solve_multi_city(
    hotel: tuple[float, float],
    places: list[Place],
    num_days: int,
    start_date: date,
    day_start: int | None = None,
    time_limit_s: int = 5,
    lang: str = "en",
) -> Schedule | None:
    """Plan a trip whose stops are too far apart for one hotel base.

    Each cluster is scheduled from its own base. An explicit transfer block
    from the travel table is inserted on the first day of the next cluster and
    counted inside that day's window.
    """
    config = get_planner_config()
    day_start = config.day_start_min if day_start is None else day_start
    window_end = config.day_end_min

    clusters = _clusters_from_places(places)
    if len(clusters) <= 1:
        return None

    centers = {str(index): cluster["center"] for index, cluster in enumerate(clusters)}
    ordered = nearest_order(centers, hotel)
    clusters = [clusters[int(index)] for index in ordered]

    allocation = allocate_days(
        {
            str(index): weighted_count(cluster["places"])
            for index, cluster in enumerate(clusters)
        },
        num_days,
    )
    # Editorial minimums (for example Luxor east and west bank) are a soft
    # floor. When the trip has enough days, give each base at least its
    # minimum, taking days from the most over-allocated base.
    for index, cluster in enumerate(clusters):
        key = str(index)
        minimum = min_days_for_base(cluster["cities"])
        while allocation.get(key, 0) < minimum and sum(allocation.values()) < num_days:
            donors = [
                donor for donor, days in allocation.items()
                if days > min_days_for_base(clusters[int(donor)]["cities"])
            ]
            if not donors:
                break
            donor = max(donors, key=lambda item: (allocation[item], item))
            allocation[donor] -= 1
            allocation[key] = allocation.get(key, 0) + 1
    # If even the minimums do not fit, report the shortfall honestly rather
    # than creating empty days.
    shortfall_warnings: list[str] = []
    for index, cluster in enumerate(clusters):
        minimum = min_days_for_base(cluster["cities"])
        allocated = allocation.get(str(index), 0)
        if allocated and allocated < minimum:
            shortfall_warnings.append(
                t(
                    lang,
                    "plan_shortfall_days",
                    cities=t(lang, "list_sep").join(
                        localize_city(lang, city) for city in cluster["cities"]
                    ),
                    extra=minimum - allocated,
                )
            )
    logs: list[str] = []

    # A long incoming road leg can consume a whole day. When that base was
    # given a single day it would get no visits at all, so borrow a day from
    # the base with the largest allocation. The threshold lives in config;
    # no city name or special case is involved.
    for position in range(1, len(clusters)):
        index_key = str(position)
        if allocation.get(index_key, 0) != 1:
            continue
        if len(clusters[position]["places"]) <= 1:
            continue
        distance = haversine_km(
            clusters[position - 1]["center"], clusters[position]["center"]
        )
        if distance < config.long_transfer_km:
            continue
        donors = [
            key for key, days in allocation.items()
            if days > 1 and key != index_key
        ]
        if not donors:
            continue
        donor = max(donors, key=lambda key: (allocation[key], key))
        allocation[donor] -= 1
        allocation[index_key] += 1
        logs.append(
            "extra day allocated to "
            f"{', '.join(clusters[position]['cities'])} after a "
            f"{distance:.0f} km incoming transfer"
        )

    dropped_reasons: dict[str, str] = {}
    warnings: list[str] = list(shortfall_warnings)
    if num_days <= len(clusters):
        warnings.append(
            t(
                lang,
                "plan_compressed_trip",
                days=num_days,
                cities=t(lang, "list_sep").join(
                    localize_city(lang, city)
                    for cluster in clusters
                    for city in cluster["cities"]
                ),
            )
        )
    merged_days: list[DayPlan] = []
    current_date = start_date
    previous_center: tuple[float, float] | None = None
    previous_city = ""
    travel_source = "osrm"
    day_number = 0
    used_bases: list[str] = []

    for index, cluster in enumerate(clusters):
        days = allocation.get(str(index), 0)
        label = t(lang, "list_sep").join(
            localize_city(lang, city) for city in cluster["cities"]
        )
        if days <= 0:
            for place in cluster["places"]:
                dropped_reasons[place.id] = t(lang, "plan_dropped_days")
            continue

        base = cluster["center"]
        if (
            not merged_days
            and haversine_km(hotel, cluster["center"]) <= config.cluster_km
        ):
            base = hotel

        prefix: list[Stop] = []
        leg_minutes = None
        leg_label = "measured"
        leg_source = "osrm"
        if previous_center is not None:
            leg_minutes, leg_source, leg_label = _travel_between_cities(
                previous_city,
                cluster["cities"][0],
                previous_center,
                cluster["center"],
            )
            if leg_source != "osrm":
                travel_source = "estimate"
            transfer_start = day_start
            # The transfer keeps its real duration. If it alone runs past the
            # visiting window the day has no room for places, which is reported
            # as a dropped reason; the transfer itself is never shortened.
            transfer_leave = transfer_start + leg_minutes
            if transfer_leave > 24 * 60:
                # A long incoming leg (for example Aswan -> Sharm El-Sheikh)
                # started at 08:00 would end at "26:01", which is not a valid
                # clock time and used to be parsed back as 08:00, so visits were
                # scheduled on top of the whole drive. Start the same drive
                # earlier so it ends by midnight and stays inside a calendar
                # day; the duration is unchanged and the day is still marked as
                # travel-only below.
                transfer_start = max(0, 24 * 60 - leg_minutes)
                transfer_leave = transfer_start + leg_minutes
            prefix.append(Stop(
                place_id=f"transfer:{index}",
                arrive=fmt(transfer_start),
                leave=fmt(transfer_leave),
                travel_from_prev_min=leg_minutes,
                name=t(
                    lang,
                    "plan_transfer_name",
                    origin=localize_city(lang, previous_city),
                    destination=localize_city(lang, cluster["cities"][0]),
                ),
                kind="transfer",
                travel_source=leg_label,
                notes=leg_label,
            ))
            warnings.append(
                t(
                    lang,
                    "plan_multi_base_leg",
                    origin=localize_city(lang, previous_city),
                    destination=label,
                    minutes=leg_minutes,
                )
            )
            if transfer_leave > window_end - 60:
                warnings.append(
                    t(
                        lang,
                        "plan_transfer_tight",
                        origin=localize_city(lang, previous_city),
                        destination=label,
                        minutes=leg_minutes,
                    )
                )
        # The prefix transfer already pushes the first visit after its arrival;
        # the day window stays the configured 08:00-18:00 so the transfer is
        # part of the day rather than appearing before it.
        matrix, source = _matrix_for_base(base, cluster["places"])
        if source == "estimate":
            travel_source = "estimate"

        transfer_leave = (
            _parse_clock(prefix[-1].leave, day_start) if prefix else day_start
        )
        usable_minutes = window_end - transfer_leave
        travel_only_first_day = (
            bool(prefix)
            and days > 1
            and usable_minutes < config.min_items_per_day * config.min_major_visit_min
        )
        first_day_start = None if travel_only_first_day else (
            transfer_leave if prefix else None
        )
        schedule = solve_schedule(
            hotel=base,
            places=cluster["places"],
            num_days=days,
            start_date=current_date,
            day_start=day_start,
            travel_matrix=matrix,
            time_limit_s=time_limit_s,
            travel_source=source,
            first_day_start=first_day_start,
            lang=lang,
            travel_only_first_day=travel_only_first_day,
        )
        if prefix and schedule.days:
            schedule.days[0].stops[:0] = prefix
            schedule.days[0].start_time = prefix[0].arrive
            if not schedule.days[0].end_time:
                schedule.days[0].end_time = prefix[-1].leave
            if not any(
                stop.kind in {"place", "activity"}
                for stop in schedule.days[0].stops
            ):
                # The incoming transfer consumed this day; flag it so a
                # zero-visit day is explained as travel, not a planner gap.
                schedule.days[0].travel_day = True

        for day in schedule.days:
            day_number += 1
            day.day = day_number
            day.base_city = label
            merged_days.append(day)

        current_date += timedelta(days=days)
        dropped_reasons.update(schedule.dropped_reasons)
        warnings.extend(schedule.warnings)
        logs.extend(schedule.logs)
        used_bases.append(label)

        last_place = None
        for day in reversed(schedule.days):
            if day.stops:
                last_id = next(
                    (stop.place_id for stop in reversed(day.stops) if stop.kind == "place"),
                    None,
                )
                last_place = next(
                    (place for place in cluster["places"] if place.id == last_id),
                    None,
                )
                break
        previous_center = (
            (last_place.lat, last_place.lng)
            if last_place is not None
            else cluster["center"]
        )
        previous_city = cluster["cities"][0]

    if used_bases:
        warnings.append(
            t(lang, "plan_multi_base", cities=t(lang, "list_sep").join(used_bases))
        )

    dropped = [
        place.id
        for cluster in clusters
        for place in cluster["places"]
        if place.id in dropped_reasons
    ]
    return Schedule(
        days=merged_days,
        dropped=list(dict.fromkeys(dropped)),
        travel_source=travel_source,
        warnings=list(dict.fromkeys(warnings)),
        dropped_reasons=dropped_reasons,
        logs=logs,
    )


def solve_from_database(
    hotel: tuple[float, float], selected_places: list[dict], num_days: int,
    start_date: date, day_start: int | None = None,
    time_limit_s: int = 5,
    lang: str = "en",
) -> Schedule:
    places = places_from_database(selected_places, lang=lang)
    multi_city = solve_multi_city(
        hotel=hotel,
        places=places,
        num_days=num_days,
        start_date=start_date,
        day_start=day_start,
        time_limit_s=time_limit_s,
        lang=lang,
    )
    if multi_city is not None:
        return multi_city

    travel_source = "osrm"
    try:
        matrix = travel_matrix_from_osrm(hotel, places)
    except (ValueError, RuntimeError):
        matrix = haversine_matrix([hotel] + [(place.lat, place.lng) for place in places])
        travel_source = "estimate"
    schedule = solve_schedule(
        hotel, places, num_days, start_date, day_start, matrix, time_limit_s,
        travel_source=travel_source, lang=lang,
    )
    if travel_source == "estimate":
        schedule.warnings.append(
            t(lang, "plan_travel_estimate")
        )
    return schedule


def _resolve_hotel(requirements: dict[str, Any], state: dict[str, Any]) -> tuple[float, float] | None:
    starting_point = requirements.get("starting_point")
    if not isinstance(starting_point, dict):
        return None

    try:
        latitude = float(starting_point["latitude"])
        longitude = float(starting_point["longitude"])
    except (KeyError, TypeError, ValueError):
        return None

    return latitude, longitude


def _trip_dates(requirements: dict[str, Any]) -> tuple[int, date]:
    start_value = requirements.get("start_date")
    try:
        start = date.fromisoformat(str(start_value)) if start_value else date.today()
    except ValueError:
        start = date.today()

    duration = requirements.get("duration_days")
    if duration:
        return max(1, int(duration)), start
    return 1, start


def scheduler_agent(state: dict[str, Any]) -> dict[str, Any]:
    lang = state_language(state)
    budget_summary = state.get("budget_summary") or {}
    if budget_summary.get("status") == "failed":
        # The budget error is an English diagnostic; show it to English users only.
        message = (
            budget_summary.get("error") if lang == "en" else None
        ) or t(lang, "budget_unavailable")
        return {"requires_user_input": True, "response": message, "agent_results": {"scheduler": {"status": "needs_budget"}}}

    included = budget_summary.get("included_places") or []
    if not included:
        return {"requires_user_input": True, "response": t(lang, "schedule_needs_places"), "agent_results": {"scheduler": {"status": "needs_places"}}}

    requirements = state.get("trip_requirements") or {}
    hotel = _resolve_hotel(requirements, state)
    if hotel is None:
        return {"requires_user_input": True, "response": t(lang, "schedule_needs_starting_point"), "agent_results": {"scheduler": {"status": "needs_starting_point"}}}

    num_days, start_date = _trip_dates(requirements)
    selected_places = [
        {
            "id": place.get("place_id"),
            "priority": place.get("priority", "must_visit"),
            # None lets the scheduler use the dataset average_visit.
            "visit_min": place.get("visit_min") or place.get("duration_minutes"),
        }
        for place in included
    ]

    try:
        schedule = solve_from_database(hotel=hotel, selected_places=selected_places, num_days=num_days, start_date=start_date, lang=lang)
    except (ValueError, RuntimeError) as exc:
        return {"requires_user_input": False, "errors": [*(state.get("errors") or []), {"agent": "scheduler", "message": str(exc)}], "response": t(lang, "schedule_failed", error=exc), "agent_results": {"scheduler": {"status": "error", "message": str(exc)}}}

    plan = {
        "hotel": {"latitude": hotel[0], "longitude": hotel[1]},
        "travel_source": schedule.travel_source,
        "warnings": list(schedule.warnings),
        "days": [
            {
                "day": day.day,
                "date": day.date,
                "start_time": day.start_time,
                "end_time": day.end_time,
                "lunch": day.lunch,
                "item_count": day.item_count,
                "window_start": day.window_start,
                "window_end": day.window_end,
                "stops": [
                    {
                        "place_id": stop.place_id,
                        "place_name": stop.name,
                        "name": stop.name,
                        "arrive": stop.arrive,
                        "leave": stop.leave,
                        "visit_duration": stop.visit_duration,
                        "travel_from_prev_min": stop.travel_from_prev_min,
                        "travel_duration": stop.travel_from_prev_min,
                        "travel_source": stop.travel_source,
                        "opening_status": stop.opening_status,
                        "kind": stop.kind,
                        "optional": stop.optional,
                        "price": stop.price,
                        "currency": stop.currency,
                        "notes": stop.notes,
                        "notes_ar": stop.notes_ar,
                        "city": stop.city,
                        "warnings": stop.warnings,
                    }
                    for stop in day.stops
                ],
                "back_at_hotel": day.back_at_hotel,
                "base_city": day.base_city,
                "travel_day": bool(getattr(day, "travel_day", False)),
                "warnings": day.warnings,
            }
            for day in schedule.days
        ],
    }

    included_by_id = {
        str(place.get("place_id") or place.get("id")): place for place in included
    }
    if schedule.dropped:
        plan["dropped_places"] = [
            {
                "place_id": place_id,
                "name": included_by_id.get(place_id, {}).get("place_name")
                or included_by_id.get(place_id, {}).get("name")
                or place_id,
                "reason": schedule.dropped_reasons.get(place_id, t(lang, "plan_dropped_generic")),
            }
            for place_id in schedule.dropped
        ]

    schedule_warnings = list(schedule.warnings)
    default_base = ""
    destination = requirements.get("destination")
    if isinstance(destination, str) and destination.strip():
        # A single-base trip that still names two adjacent cities (Cairo and
        # Giza) should show both as the base, not just the first one.
        default_base = t(lang, "list_sep").join(
            localize_city(lang, city.strip())
            for city in destination.split(",")
            if city.strip()
        )
    for day in plan["days"]:
        if default_base and not day.get("base_city"):
            day["base_city"] = default_base
        schedule_warnings.extend(day["warnings"])
        for stop in day["stops"]:
            schedule_warnings.extend(stop["warnings"])

    # Destination notes (an omitted city, a compressed trip, a city with no
    # stored places) and dropped-place reasons are the most important thing the
    # traveller must see, so they lead the short user-facing list.
    priority_warnings: list[str] = []

    def add_warning(warning: object) -> None:
        # Collapse whitespace so the same note coming from two stages (for
        # example a dropped-place reason generated by both the solver and the
        # plan builder) is shown once and cannot crowd out a real warning.
        text = " ".join(str(warning or "").split())
        if text and text not in priority_warnings:
            priority_warnings.append(text)

    for warning in state.get("destination_warnings") or []:
        add_warning(warning)
    dropped_items = [
        item for item in plan.get("dropped_places") or [] if isinstance(item, dict)
    ]
    if dropped_items:
        dropped_names = t(lang, "list_sep").join(
            str(item.get("name") or item.get("place_id")) for item in dropped_items
        )
        dropped_reasons = list(dict.fromkeys(
            str(item.get("reason")) for item in dropped_items if item.get("reason")
        ))
        if dropped_names and dropped_reasons:
            add_warning(
                t(
                    lang,
                    "plan_dropped_places",
                    places=dropped_names,
                    reason="; ".join(dropped_reasons),
                )
            )
    for warning in schedule_warnings:
        add_warning(warning)

    # Only the most important notes are shown in the reply; the full list is
    # kept in structured data for debugging, and the overflow goes to logs.
    plan["warnings_all"] = priority_warnings
    plan["warnings"] = priority_warnings[: get_planner_config().max_user_warnings]
    plan["logs"] = list(dict.fromkeys([
        *(getattr(schedule, "logs", None) or []),
        *priority_warnings[get_planner_config().max_user_warnings:],
    ]))

    scheduled_visits = any(
        stop.kind in {"place", "activity"}
        for day in schedule.days
        for stop in day.stops
    )
    if not scheduled_visits and (schedule.dropped or schedule.days):
        # A plan with no scheduled place or activity is a real failure. When
        # only some places did not fit they are reported with reasons instead
        # of failing the whole trip, so a tight 2-day plan still shows both
        # cities.
        place_names = {
            str(place.get("place_id") or place.get("id")): place.get("place_name") or place.get("name")
            for place in included
        }
        names = t(lang, "list_sep").join(
            str(place_names.get(place_id) or place_id)
            for place_id in schedule.dropped
        ) or t(lang, "list_sep").join(place_names.values())
        return {
            "requires_user_input": True,
            "retry_budget": False,
            "budget_retries": 0,
            "response": t(lang, "schedule_places_dont_fit", names=names),
            "agent_results": {
                "scheduler": {
                    "status": "failed",
                    "dropped_place_ids": list(schedule.dropped),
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


__all__ = [
    "Place",
    "Stop",
    "DayPlan",
    "Schedule",
    "haversine_matrix",
    "solve_schedule",
    "solve_multi_city",
    "solve_from_database",
    "scheduler_agent",
    "create_scheduler_agent",
]
