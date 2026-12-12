"""Editorial importance for places, read from data (never hard-coded by city).

The file ``backend/data/place_importance.json`` maps each place
``external_id`` to an importance from 1 (minor) to 5 (must see) and a
``must_see`` flag. A row's value is only seeded when it is confident; the
whole file is marked ``verified: false`` until a human checks it.

The DB columns ``places.importance`` and ``places.must_see`` (added by
``migrations/005_place_importance.sql`` and populated by
``scripts/seed_place_importance.py``) win when present, so an administrator
can raise or lower a value without a code change. A place that is absent from
both falls back to importance 3 (ordinary sightseeing), which keeps the
planner total for any newly imported city.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "place_importance.json"

DEFAULT_IMPORTANCE = 3
MIN_IMPORTANCE = 1
MAX_IMPORTANCE = 5


@lru_cache(maxsize=1)
def _load_rows() -> dict[str, dict[str, Any]]:
    try:
        with DATA_PATH.open(encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return {}
    rows = payload.get("places") if isinstance(payload, dict) else None
    return rows if isinstance(rows, dict) else {}


def importance_row(external_id: str | None) -> dict[str, Any]:
    rows = _load_rows()
    return dict(rows.get(str(external_id or ""), {}))


def clamp_importance(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return DEFAULT_IMPORTANCE
    return max(MIN_IMPORTANCE, min(MAX_IMPORTANCE, number))


def importance_for(place: Any) -> int:
    """Return the importance for an ORM row or a serialized place dict."""
    if place is None:
        return DEFAULT_IMPORTANCE
    if isinstance(place, dict):
        value = place.get("importance")
        external_id = place.get("external_id")
    else:
        value = getattr(place, "importance", None)
        external_id = getattr(place, "external_id", None)
    if value is not None:
        return clamp_importance(value)
    return clamp_importance(importance_row(external_id).get("importance"))


def must_see_for(place: Any) -> bool:
    if place is None:
        return False
    if isinstance(place, dict):
        value = place.get("must_see")
        external_id = place.get("external_id")
    else:
        value = getattr(place, "must_see", None)
        external_id = getattr(place, "external_id", None)
    if value is not None:
        return bool(value)
    return bool(importance_row(external_id).get("must_see"))


def importance_weight(place: Any) -> float:
    """Weight used when allocating days: must-sees need proportionally more time."""
    importance = importance_for(place)
    if must_see_for(place):
        return float(importance) + 1.0
    return float(importance)


def weighted_count(places: list[Any]) -> float:
    return sum(importance_weight(place) for place in places)


__all__ = [
    "DEFAULT_IMPORTANCE",
    "MIN_IMPORTANCE",
    "MAX_IMPORTANCE",
    "clamp_importance",
    "importance_for",
    "importance_row",
    "importance_weight",
    "must_see_for",
    "weighted_count",
]
