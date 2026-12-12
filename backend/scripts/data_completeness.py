"""G12: write DATA_COMPLETENESS.md from the active places table.

The table is evidence, not a planner input. It counts what is actually stored
so missing price/hours/duration/coordinates/sub-area data is visible instead
of being guessed.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select

from agent.tools.place_areas import sub_area_for
from database import SessionLocal
from models.place import Place

REPO_ROOT = BACKEND_DIR.parent
ACTIVITIES_PATH = BACKEND_DIR / "data" / "activities.json"
OUTPUT_PATH = REPO_ROOT / "DATA_COMPLETENESS.md"


def _has_price(value) -> bool:
    if not isinstance(value, dict):
        return False
    for ticket in value.values():
        if isinstance(ticket, dict) and ticket.get("amount") is not None:
            return True
        if isinstance(ticket, (int, float)) and not isinstance(ticket, bool):
            return True
    return False


def _has_hours(value) -> bool:
    return isinstance(value, dict) and any(
        item not in (None, "", [], {}) for item in value.values()
    )


def _activity_counts() -> dict[str, int]:
    try:
        with ACTIVITIES_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    counts: dict[str, int] = defaultdict(int)
    for activity in data.get("activities") or []:
        city = str(activity.get("city") or "").strip()
        if city:
            counts[city] += 1
    return dict(counts)


def build_rows(places: list[Place]) -> tuple[list[dict], dict]:
    activities = _activity_counts()
    rows = []
    for place in places:
        metadata = getattr(place, "place_metadata", None) or {}
        rows.append(
            {
                "city": str(place.city),
                "place": place.name,
                "external_id": place.external_id,
                "price": _has_price(place.ticket_price),
                "hours": _has_hours(place.opening_hours),
                "duration": place.average_visit is not None,
                "coordinates": place.latitude is not None and place.longitude is not None,
                "sub_area": bool(
                    sub_area_for(
                        place.city,
                        place.external_id,
                        place.name,
                        metadata,
                    )
                ),
                "price_status": place.price_status,
                "hours_status": place.hours_status,
                "importance": getattr(place, "importance", None) is not None,
                "must_see": bool(getattr(place, "must_see", False)),
                "verified": bool(
                    (metadata.get("flags") or {}).get("verified")
                )
                if isinstance(metadata.get("flags"), dict)
                else False,
            }
        )

    by_city: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_city[row["city"]].append(row)

    city_rows = []
    for city in sorted(by_city):
        items = by_city[city]
        city_rows.append(
            {
                "city": city,
                "places": len(items),
                "price": sum(item["price"] for item in items),
                "hours": sum(item["hours"] for item in items),
                "duration": sum(item["duration"] for item in items),
                "coordinates": sum(item["coordinates"] for item in items),
                "sub_area": sum(item["sub_area"] for item in items),
                "importance": sum(item["importance"] for item in items),
                "must_see": sum(item["must_see"] for item in items),
                "activities": activities.get(city, 0),
                "verified": sum(item["verified"] for item in items),
            }
        )

    totals = {
        "places": len(rows),
        "price": sum(row["price"] for row in rows),
        "hours": sum(row["hours"] for row in rows),
        "duration": sum(row["duration"] for row in rows),
        "coordinates": sum(row["coordinates"] for row in rows),
        "sub_area": sum(row["sub_area"] for row in rows),
        "importance": sum(row["importance"] for row in rows),
        "must_see": sum(row["must_see"] for row in rows),
        "activities": sum(activities.values()),
        "verified": sum(row["verified"] for row in rows),
    }
    return city_rows, totals


def render(city_rows: list[dict], totals: dict) -> str:
    lines = [
        "# Data Completeness",
        "",
        f"Generated from the active places table on {date.today().isoformat()} "
        "(importance/must-see columns added in the Part A fix round).",
        "",
        "Unknown price or opening hours are shown as «غير متاح» in the plan and are",
        "excluded from the confirmed total; they are never guessed. Seed rows are",
        "`verified: false` and only carry facts that are certain (name, city, category,",
        "approximate location).",
        "",
        "| City | Places | With price | With hours | With duration | With coordinates | With sub-area | With importance | Must-see | Activities | Verified |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in city_rows:
        lines.append(
            "| {city} | {places} | {price} | {hours} | {duration} | {coordinates} | "
            "{sub_area} | {importance} | {must_see} | {activities} | {verified} |".format(
                **row
            )
        )
    lines.append(
        "| **Total** | **{places}** | **{price}** | **{hours}** | **{duration}** | "
        "**{coordinates}** | **{sub_area}** | **{importance}** | **{must_see}** | "
        "**{activities}** | **{verified}** |".format(**totals)
    )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- `With price` counts places with at least one ticket amount; a place with",
            "  an empty price object is not counted.",
            "- `With hours` counts places with a non-empty opening-hours object.",
            "- `With sub-area` uses `backend/data/place_areas.json` and the place metadata.",
            "- `With importance` counts rows with a 1–5 editorial rank from",
            "  `backend/data/place_importance.json` (migration `005_place_importance.sql`,",
            "  seeded by `backend/scripts/seed_place_importance.py`). Five seed rows were",
            "  skipped because no confident value was available; they remain unranked and",
            "  are treated as importance 1 by the planner.",
            "- `Must-see` counts rows whose `must_see` flag is true. It is seeded only from",
            "  confident editorial values, and every row is still `verified: false`.",
            "- `Verified` counts rows whose metadata flag is explicitly true; all rows",
            "  remain false pending human review.",
            "",
            "## What is still thin",
            "",
            "Hurghada, Saint Catherine, Sharm El-Sheikh and Siwa Oasis have no known ticket",
            "price and only one place with a stored visit duration. Multi-day plans for",
            "those cities therefore produce one-visit days and explicit \"did not fit\"",
            "notes. That is a data gap, not a planner defect; adding priced, timed places",
            "(or reducing the requested days) is the fix.",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(output_path: Path = OUTPUT_PATH) -> str:
    db = SessionLocal()
    try:
        places = (
            db.execute(
                select(Place)
                .where(Place.is_active.is_(True))
                .order_by(Place.city, Place.name)
            )
            .scalars()
            .all()
        )
    finally:
        db.close()
    city_rows, totals = build_rows(places)
    text = render(city_rows, totals)
    output_path.write_text(text, encoding="utf-8")
    return text


if __name__ == "__main__":
    print(write_report())
