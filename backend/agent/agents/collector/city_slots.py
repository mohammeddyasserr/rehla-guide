"""Ordered, merged city slots for trip requirements.

The trip requirements dictionary keeps an ordered ``cities`` list as the source
of truth and mirrors it into the legacy ``destination`` string so older code,
the scheduler, and the tests that still read ``destination`` keep working.

Merge rules (G3):

* a later city mention appends and de-duplicates;
* only explicit language replaces or removes cities
  (``بدل/غير/شيل/ضيف/كمان``, ``replace/remove/add``);
* a whole-country request is stored as ``destination_scope = "country"``;
* a message that does not name a city leaves the slots untouched.

Nothing here is city-specific: names are canonicalised through the DB-backed
registry, so a new database city needs no code change.
"""

from __future__ import annotations

from typing import Any

from agent.tools.city_registry import is_country_name, resolve_city

COUNTRY_DESTINATION = "Egypt"

# Internal requirement keys that describe the city slot rather than a value the
# user typed. They are stored alongside the trip requirements and preserved by
# the collector's update filter.
CITY_SLOT_KEYS = ("cities", "destination_op", "destination_scope")


def canonical_city(value: Any) -> str | None:
    """Canonical registry name for one city, or the trimmed input."""
    text = str(value or "").strip()
    if not text:
        return None
    record = resolve_city(text)
    return record.name if record is not None else text


def city_list(requirements: dict[str, Any] | None) -> list[str]:
    """The ordered city list, deriving it from a legacy destination if needed."""
    requirements = requirements or {}
    ordered: list[str] = []
    raw = requirements.get("cities")
    if isinstance(raw, (list, tuple)):
        for item in raw:
            name = canonical_city(item)
            if name and name not in ordered:
                ordered.append(name)
    if ordered:
        return ordered

    destination = requirements.get("destination")
    if (
        isinstance(destination, str)
        and destination.strip()
        and not is_country_name(destination)
    ):
        for part in destination.split(","):
            name = canonical_city(part.strip())
            if name and name not in ordered:
                ordered.append(name)
    return ordered


def _normalize_incoming(values: Any) -> list[str]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return []
    resolved = [canonical_city(item) for item in values]
    return list(dict.fromkeys(name for name in resolved if name))


def merge_city_slots(
    requirements: dict[str, Any] | None,
    updated: dict[str, Any] | None,
) -> dict[str, Any]:
    """Apply this turn's city update to the stored slots.

    ``updated`` may carry ``cities`` (ordered names), ``destination`` (legacy
    string produced by extraction or the model), ``destination_op``
    (``merge``/``replace``/``remove``) and ``destination_scope`` (``country``).
    The returned dict always mirrors the final list into ``destination`` and
    removes the internal keys so the caller stores a clean requirement dict.
    """
    requirements = requirements or {}
    result = dict(updated or {})

    incoming = result.pop("cities", None)
    op = result.pop("destination_op", None)
    scope = result.pop("destination_scope", None)

    if incoming is None:
        destination = result.get("destination")
        if isinstance(destination, str) and destination.strip():
            if is_country_name(destination):
                scope = scope or "country"
            else:
                incoming = [part.strip() for part in destination.split(",") if part.strip()]

    # A whole-country request is a scope, not a city list.
    if scope == "country":
        result["cities"] = []
        result["destination"] = COUNTRY_DESTINATION
        result["destination_scope"] = "country"
        return result

    incoming_names = _normalize_incoming(incoming)
    if not incoming and incoming is not None:
        incoming_names = []

    if not incoming_names:
        # Nothing named and no explicit country scope: leave the slots alone.
        # A bare ``remove`` with no names is a no-op rather than a wipe.
        return result

    existing = city_list(requirements)
    existing_scope = requirements.get("destination_scope")

    if op == "remove":
        new_cities = [city for city in existing if city not in incoming_names]
    elif op == "replace":
        new_cities = list(incoming_names)
    else:
        base = [] if existing_scope == "country" else existing
        new_cities = list(dict.fromkeys([*base, *incoming_names]))

    result["cities"] = new_cities
    result["destination"] = ", ".join(new_cities) if new_cities else None
    result["destination_scope"] = None
    return result


__all__ = [
    "CITY_SLOT_KEYS",
    "COUNTRY_DESTINATION",
    "canonical_city",
    "city_list",
    "merge_city_slots",
]
