"""City-pair travel rules as data.

The scheduler reads this table before asking a router. A stored row carries an
explicit source and label (``osrm``/``measured`` or
``curated_estimate``/``estimate``); a missing pair is resolved by OSRM and then
by a clearly labelled straight-line estimate. No city-specific branch lives in
the solver.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "city_travel.json"


def _key(value: str) -> str:
    return " ".join(str(value or "").strip().casefold().split())


@dataclass(frozen=True)
class TravelLeg:
    origin: str
    destination: str
    mode: str
    duration_min: int
    source: str
    label: str
    notes: str | None = None


@lru_cache(maxsize=1)
def _pairs() -> dict[tuple[str, str], TravelLeg]:
    try:
        with _DATA_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    rows = data.get("pairs") if isinstance(data, dict) else []
    result: dict[tuple[str, str], TravelLeg] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        origin = str(row.get("from") or "").strip()
        destination = str(row.get("to") or "").strip()
        try:
            duration = int(row.get("duration_min"))
        except (TypeError, ValueError):
            continue
        if not origin or not destination or duration <= 0:
            continue
        leg = TravelLeg(
            origin=origin,
            destination=destination,
            mode=str(row.get("mode") or "road"),
            duration_min=duration,
            source=str(row.get("source") or "curated_estimate"),
            label=str(row.get("label") or ("measured" if row.get("source") == "osrm" else "estimate")),
            notes=row.get("notes"),
        )
        result[(_key(origin), _key(destination))] = leg
        # A road transfer is normally symmetric; store the reverse as well.
        result.setdefault((_key(destination), _key(origin)), TravelLeg(
            **{**leg.__dict__, "origin": destination, "destination": origin}
        ))
    return result


def reset_travel_table() -> None:
    _pairs.cache_clear()


def lookup_city_pair(origin: str, destination: str) -> TravelLeg | None:
    if not origin or not destination:
        return None
    return _pairs().get((_key(origin), _key(destination)))


def all_pairs() -> list[TravelLeg]:
    return list(_pairs().values())


__all__ = [
    "TravelLeg",
    "all_pairs",
    "lookup_city_pair",
    "reset_travel_table",
]
