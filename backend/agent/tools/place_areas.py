"""Optional place sub-areas loaded from ``backend/data/place_areas.json``.

The solver groups stops by sub-area before proximity, so a day on Luxor's west
bank is not split by an east-bank temple. Because the mapping is data, a new
district (or a new city) is added without touching scheduling code.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "place_areas.json"


@lru_cache(maxsize=1)
def _areas() -> dict[str, dict[str, str]]:
    try:
        with _DATA_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    cities = data.get("cities") if isinstance(data, dict) else {}
    if not isinstance(cities, dict):
        return {}
    result: dict[str, dict[str, str]] = {}
    for city, mapping in cities.items():
        if isinstance(mapping, dict):
            result[str(city)] = {
                str(key): str(value)
                for key, value in mapping.items()
                if value
            }
    return result


def reset_place_areas() -> None:
    _areas.cache_clear()


def sub_area_for(
    city: str | None,
    external_id: str | None = None,
    name: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """Return the stored sub-area, preferring an explicit metadata value.

    ``metadata`` is the place's JSONB metadata; when an importer already stored
    ``sub_area`` there it wins. Otherwise the data file is consulted by stable
    external id, then by English name as a convenience.
    """
    metadata = metadata if isinstance(metadata, dict) else {}
    raw = metadata.get("raw") if isinstance(metadata.get("raw"), dict) else {}
    explicit = metadata.get("sub_area") or raw.get("sub_area")
    if explicit:
        return str(explicit)

    city_map = _areas().get(str(city or "").strip())
    if not city_map:
        return None
    if external_id and str(external_id) in city_map:
        return city_map[str(external_id)]
    if name:
        folded = str(name).strip().casefold()
        for key, value in city_map.items():
            if key.casefold() == folded:
                return value
    return None


__all__ = ["reset_place_areas", "sub_area_for"]
