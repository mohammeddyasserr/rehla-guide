"""Activity catalogue loaded from ``backend/data/activities.json``.

Seeded rows are intentionally conservative: names, cities, durations, and time
of day are well-known, while prices/hours stay null unless certain. Every row
carries ``verified = false`` so a human can review it before the data is trusted
as fact.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "activities.json"

_VALID_TIMES = {"sunrise", "morning", "afternoon", "sunset", "evening", "any"}


@dataclass(frozen=True)
class Activity:
    id: str
    city: str
    name_en: str
    name_ar: str
    duration_min: int
    time_of_day: str = "any"
    price: float | None = None
    currency: str | None = None
    optional: bool = True
    sub_area: str | None = None
    notes: str | None = None
    notes_ar: str | None = None
    verified: bool = False
    kind: str = "activity"
    linked_place_keyword: str | None = None

    def display_name(self, lang: str = "en") -> str:
        return self.name_ar if lang == "ar" and self.name_ar else self.name_en


@lru_cache(maxsize=1)
def _all_activities() -> tuple[Activity, ...]:
    try:
        with _DATA_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return ()
    rows = data.get("activities") if isinstance(data, dict) else []
    activities: list[Activity] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        activity_id = str(row.get("id") or "").strip()
        city = str(row.get("city") or "").strip()
        name_en = str(row.get("name_en") or "").strip()
        if not activity_id or not city or not name_en:
            continue
        try:
            duration = int(row.get("duration_min"))
        except (TypeError, ValueError):
            continue
        if duration <= 0:
            continue
        price = row.get("price")
        try:
            price = float(price) if price is not None else None
        except (TypeError, ValueError):
            price = None
        time_of_day = str(row.get("time_of_day") or "any").casefold()
        activities.append(
            Activity(
                id=activity_id,
                city=city,
                name_en=name_en,
                name_ar=str(row.get("name_ar") or name_en),
                duration_min=duration,
                time_of_day=time_of_day if time_of_day in _VALID_TIMES else "any",
                price=price,
                currency=row.get("currency"),
                optional=bool(row.get("optional", True)),
                sub_area=row.get("sub_area"),
                notes=row.get("notes"),
                notes_ar=row.get("notes_ar"),
                verified=bool(row.get("verified", False)),
                kind=str(row.get("kind") or "activity"),
                linked_place_keyword=row.get("linked_place_keyword"),
            )
        )
    return tuple(activities)


def reset_activities() -> None:
    _all_activities.cache_clear()


def all_activities() -> list[Activity]:
    return list(_all_activities())


def activities_for_city(city: str) -> list[Activity]:
    key = str(city or "").strip().casefold()
    return [activity for activity in _all_activities() if activity.city.casefold() == key]


def activities_for_cities(cities: list[str]) -> list[Activity]:
    wanted = {str(city).strip().casefold() for city in cities if str(city).strip()}
    return [
        activity
        for activity in _all_activities()
        if activity.city.casefold() in wanted
    ]


__all__ = [
    "Activity",
    "activities_for_cities",
    "activities_for_city",
    "all_activities",
    "reset_activities",
]
