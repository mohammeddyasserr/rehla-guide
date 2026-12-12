"""Normalize the immutable RehlaAI tourism dataset into database-ready rows.

This module is deliberately pure: it never imports the database, never writes
files, and never mutates the source JSON. Unknown prices are preserved as
unknown (never zero), unknown hours are never treated as closed, and estimated
or unverified source labels are carried into metadata rather than upgraded.

The output is a dictionary per place with the same field names as
``models.place.Place``:
    external_id, name, name_ar, description, description_ar, city, address,
    category, latitude, longitude, ticket_price, opening_hours, average_visit,
    documents, is_active, place_metadata, price_status, hours_status
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

PRICE_STATUSES = {
    "known",
    "foreigner_only",
    "free",
    "free_unconfirmed",
    "unavailable",
    "conflicting",
    "unknown",
}

HOURS_STATUSES = {
    "parsed",
    "derived",
    "verified",
    "conditional",
    "trip_based",
    "conflicting",
    "unknown",
}

ALLOWED_CATEGORIES = {
    "historical",
    "museum",
    "religious",
    "recreational",
    "nature",
    "cultural",
}

_VISITOR_FIELDS = (
    "egyptian_adult",
    "egyptian_student",
    "egyptian_child",
    "foreigner_adult",
    "foreigner_student",
    "foreigner_child",
)

_CLOCK_RANGE = re.compile(
    r"^\s*~?\s*(?P<open_h>\d{1,2}):(?P<open_m>\d{2})\s*[–—\-]\s*"
    r"(?P<close_h>\d{1,2}):(?P<close_m>\d{2})"
)

_CONDITIONAL_HOURS_MARKERS = (
    "no official hours",
    "no fixed hours",
    "except prayer",
    "other churches",
    "monastery:",
    "street open 24 hours; monuments",
    "shops usually",
    "not confirmed",
    "sources conflict",
    "possibly",
)

_TRIP_HOURS_TYPES = {"trip_based"}
# open_air/open_market alone does not mean "conditional"; if there is no clock
# range the result is `unknown`, which the scheduler must not read as closed.
_CONDITIONAL_HOURS_TYPES = {"variable", "limited_hours"}

_TICKET_NEGATIVE_TERMS = (
    "cart",
    "tram",
    "train",
    "boat",
    "camera",
    "parking",
    "guide",
    "panorama",
    "mut temple",
    "festival",
    "interior",
    "tomb of",
    "serapeum",
    "pyramid of",
    "noble tombs",
    "southern tomb",
    "add-on",
    "extra",
)

_TICKET_POSITIVE_TERMS = (
    ("standard", 4),
    ("area", 4),
    ("entry", 3),
    ("admission", 3),
    ("inclusive", 2),
    ("visitor", 3),
)


class NormalizationError(ValueError):
    """A record is too incomplete or contradictory to import safely."""


@dataclass
class NormalizationResult:
    places: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    global_warnings: list[str] = field(default_factory=list)

    @property
    def rejected(self) -> int:
        return len(self.errors)


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _number(value: Any) -> float | int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = value
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(float(number)):
        return None
    return number


def _coordinate(value: Any, *, minimum: float, maximum: float) -> float | None:
    number = _number(value)
    if number is None or number < minimum or number > maximum:
        return None
    return float(number)


def _ticket_score(name: str) -> int:
    lowered = name.casefold()
    score = 0
    for term, weight in _TICKET_POSITIVE_TERMS:
        if term in lowered:
            score += weight
    for term in _TICKET_NEGATIVE_TERMS:
        if term in lowered:
            score -= 6
    return score


def _select_ticket(rows: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    if not rows:
        return None, []
    scored = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        name = _text(row.get("name")) or f"ticket {index + 1}"
        scored.append((_ticket_score(name), -index, row))
    if not scored:
        return None, []
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected = scored[0][2]
    rejected = [
        {"name": _text(row.get("name")) or "unnamed ticket", "score": score}
        for score, _negative_index, row in scored[1:]
    ]
    return selected, rejected


def _likely_free_without_ticket(raw: dict[str, Any]) -> bool:
    hours = raw.get("opening_hours") if isinstance(raw.get("opening_hours"), dict) else {}
    hours_type = _text(hours.get("hours_type")) or ""
    category = (_text(raw.get("category")) or "").casefold()
    name = (_text(raw.get("name_en")) or _text(raw.get("name")) or "").casefold()

    if hours_type in {"open_air", "open_market"}:
        return True
    if category == "religious" and any(
        term in name for term in ("mosque", "church", "synagogue")
    ):
        return True
    return any(term in name for term in ("street", "bazaar", "colossi"))


def _normalize_prices(
    raw: dict[str, Any],
    *,
    warnings: list[str],
) -> tuple[str, dict[str, dict[str, Any]], dict[str, Any]]:
    prices = raw.get("prices")
    if not isinstance(prices, dict):
        return "unavailable", {}, {"reason": "no prices object", "selected": None}

    rows = prices.get("tickets")
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    confidence = (_text(prices.get("confidence")) or "unknown").casefold()
    currency = (_text(prices.get("currency")) or "").upper()

    selected, rejected = _select_ticket(rows)
    selection = {
        "confidence": confidence,
        "selected_ticket": _text(selected.get("name")) if selected else None,
        "selected_ticket_score": _ticket_score(_text(selected.get("name")) or "") if selected else None,
        "rejected_tickets": rejected,
        "ticket_rows": len(rows),
        "currency": currency or None,
        "note": _text(prices.get("note")),
        "source": _text(prices.get("source")),
        "checked_on": _text(prices.get("checked_on")),
    }

    if not rows:
        if confidence in {"conflicting", "low_conflicting_sources"}:
            return "conflicting", {}, {**selection, "reason": "no ticket rows and conflicting sources"}
        if _likely_free_without_ticket(raw):
            return "free_unconfirmed", {}, {**selection, "reason": "no ticket rows; likely free but unconfirmed"}
        return "unavailable", {}, {**selection, "reason": "no ticket rows"}

    if selected is None:
        warnings.append("Price rows exist but none could be selected.")
        return "unavailable", {}, {**selection, "reason": "no selectable ticket row"}

    ticket_price: dict[str, dict[str, Any]] = {}
    if not re.fullmatch(r"[A-Z]{3}", currency):
        warnings.append("Ticket prices exist but the currency is missing or invalid; prices were not imported.")
        return "unavailable", {}, {**selection, "reason": "missing or invalid currency"}

    for field_name in _VISITOR_FIELDS:
        amount = _number(selected.get(field_name))
        if amount is None:
            continue
        if amount < 0:
            warnings.append(f"Negative price ignored for {field_name}.")
            continue
        ticket_price[field_name] = {"amount": amount, "currency": currency}

    if not ticket_price:
        warnings.append("Selected ticket row has no usable visitor price.")
        return "unavailable", {}, {**selection, "reason": "selected row has no usable prices"}

    egyptian_adult = "egyptian_adult" in ticket_price
    foreigner_adult = "foreigner_adult" in ticket_price

    if confidence in {"conflicting", "low_conflicting_sources"}:
        status = "conflicting"
    elif egyptian_adult and foreigner_adult:
        status = "known"
    elif foreigner_adult:
        status = "foreigner_only"
    elif egyptian_adult:
        status = "known"
        warnings.append("Only an Egyptian adult price is available; foreign visitor pricing is missing.")
    else:
        status = "unavailable"
        warnings.append("No adult price is available in the selected ticket row.")

    if any(key.endswith("_child") for key in ticket_price):
        selection["child_price_available"] = True
    else:
        selection["child_price_available"] = False

    if status in {"known", "foreigner_only", "conflicting"} and not selection["child_price_available"]:
        warnings.append("No child price in the source; do not infer one from the adult price.")

    return status, ticket_price, selection


def _parse_clock(text: str) -> tuple[str, str] | None:
    match = _CLOCK_RANGE.match(text)
    if not match:
        return None
    open_hour = int(match.group("open_h"))
    close_hour = int(match.group("close_h"))
    if open_hour > 23 or close_hour > 23:
        return None
    open_time = f"{open_hour:02d}:{match.group('open_m')}"
    close_time = f"{close_hour:02d}:{match.group('close_m')}"
    if close_time <= open_time:
        return None
    return open_time, close_time


def _closed_weekdays(closed_days: Any) -> tuple[set[str], bool]:
    if not isinstance(closed_days, list):
        return set(), False
    closed: set[str] = set()
    ambiguous = False
    for entry in closed_days:
        value = (_text(entry) or "").casefold()
        if not value:
            continue
        if "possibly" in value or "conflict" in value:
            ambiguous = True
        for day in WEEKDAYS:
            if day in value:
                closed.add(day)
    return closed, ambiguous


def _normalize_hours(
    raw: dict[str, Any],
    *,
    warnings: list[str],
) -> tuple[str, dict[str, dict[str, str]], dict[str, Any]]:
    hours = raw.get("opening_hours")
    if not isinstance(hours, dict):
        return "unknown", {}, {"reason": "no opening_hours object"}

    daily_hours = _text(hours.get("daily_hours"))
    confidence = (_text(hours.get("confidence")) or "unknown").casefold()
    hours_type = (_text(hours.get("hours_type")) or "unknown").casefold()
    closed_days_raw = hours.get("closed_days")
    parse_info = {
        "daily_hours": daily_hours,
        "confidence": confidence,
        "hours_type": hours_type,
        "closed_days": closed_days_raw,
        "last_entry": _text(hours.get("last_entry")),
        "ramadan_hours": _text(hours.get("ramadan_hours")),
        "notes": _text(hours.get("notes")),
        "checked_on": _text(hours.get("checked_on")),
    }

    if confidence in {"conflicting", "low_conflicting_sources"}:
        return "conflicting", {}, {**parse_info, "reason": "conflicting sources"}
    if daily_hours and "sources conflict" in daily_hours.casefold():
        return "conflicting", {}, {**parse_info, "reason": "daily_hours text reports conflicting sources"}
    if hours_type in _TRIP_HOURS_TYPES:
        return "trip_based", {}, {**parse_info, "reason": "schedules depend on an operator"}
    if not daily_hours:
        return "unknown", {}, {**parse_info, "reason": "no daily_hours text"}

    lowered = daily_hours.casefold()
    conditional = any(marker in lowered for marker in _CONDITIONAL_HOURS_MARKERS)
    conditional = conditional or hours_type in _CONDITIONAL_HOURS_TYPES

    parsed = _parse_clock(daily_hours)
    if parsed is None:
        if conditional:
            return "conditional", {}, {**parse_info, "reason": "hours are conditional or not machine-readable"}
        return "unknown", {}, {**parse_info, "reason": "no clock range at the start of daily_hours"}

    closed, ambiguous_closed = _closed_weekdays(closed_days_raw)
    if ambiguous_closed:
        return "conditional", {}, {**parse_info, "reason": "closed days are conflicting"}
    if conditional:
        return "conditional", {}, {**parse_info, "reason": "hours are conditional", "parsed_range": list(parsed)}
    if len(closed) == len(WEEKDAYS):
        return "unknown", {}, {**parse_info, "reason": "every weekday is marked closed"}

    open_time, close_time = parsed
    opening_hours = {
        day: {"open": open_time, "close": close_time}
        for day in WEEKDAYS
        if day not in closed
    }
    return "derived", opening_hours, {
        **parse_info,
        "reason": "single clock range expanded across open weekdays",
        "parsed_range": [open_time, close_time],
        "closed_weekdays": sorted(closed),
    }


def _metadata_city(city: str | None) -> str | None:
    return city


def normalize_place(
    raw: dict[str, Any],
    *,
    dataset_meta: dict[str, Any] | None = None,
    source_file: str | None = None,
    source_sha256: str | None = None,
    batch_id: str | None = None,
) -> dict[str, Any]:
    """Normalize one place. Raises ``NormalizationError`` only for fatal issues."""
    if not isinstance(raw, dict):
        raise NormalizationError("place record is not an object")

    place_id = _text(raw.get("place_id")) or _text(raw.get("id"))
    legacy_id = _text(raw.get("id"))
    if not place_id:
        raise NormalizationError("missing place_id/id")
    if legacy_id and legacy_id != place_id:
        raise NormalizationError(f"place_id/id mismatch: {place_id!r} vs {legacy_id!r}")
    if len(place_id) > 128:
        raise NormalizationError("place_id exceeds 128 characters")

    name = _text(raw.get("name_en")) or _text(raw.get("name"))
    if not name:
        raise NormalizationError("missing name_en/name")
    city = _text(raw.get("city"))
    if not city:
        raise NormalizationError("missing city")

    raw_category = raw.get("category")
    if isinstance(raw_category, dict):
        category_main = _text(raw_category.get("main"))
    else:
        category_main = _text(raw_category)
    if not category_main:
        raise NormalizationError("missing category")
    category_main = category_main.casefold()

    coordinates = raw.get("coordinates") if isinstance(raw.get("coordinates"), dict) else {}
    latitude = _coordinate(coordinates.get("lat"), minimum=-90, maximum=90)
    longitude = _coordinate(coordinates.get("lng"), minimum=-180, maximum=180)

    warnings: list[str] = []
    if category_main not in ALLOWED_CATEGORIES:
        warnings.append(f"Category {category_main!r} is not in the dataset taxonomy.")
    if latitude is None or longitude is None:
        warnings.append("Coordinates are missing or invalid; no coordinates were invented.")

    duration = _number(raw.get("recommended_duration_minutes"))
    average_visit: int | None
    if duration is None or duration <= 0:
        average_visit = None
        if raw.get("recommended_duration_minutes") is not None:
            warnings.append("recommended_duration_minutes is invalid; average_visit left empty.")
    else:
        average_visit = int(round(float(duration)))
        if average_visit < 90:
            warnings.append(f"Duration below the scheduler's current 90-minute floor ({average_visit} min).")

    verification_status = _text(raw.get("verification_status")) or "unknown"
    if verification_status.casefold() != "verified":
        warnings.append(f"Source verification_status is {verification_status!r}; it is not official verification.")

    coordinates_status = _text(raw.get("coordinates_verification_status")) or "unknown"
    if coordinates_status.casefold() in {"estimated", "approximate"}:
        warnings.append(f"Coordinates are {coordinates_status}; verify with a maps API before routing.")

    price_status, ticket_price, price_selection = _normalize_prices(raw, warnings=warnings)
    hours_status, opening_hours, hours_parse = _normalize_hours(raw, warnings=warnings)

    name_ar = _text(raw.get("name_ar"))
    description_ar = _text(raw.get("description_ar"))
    if not name_ar:
        warnings.append("Arabic name is missing.")
    if not description_ar:
        warnings.append("Arabic description is missing.")

    flags = {
        "egyptian_adult_zero": (
            ticket_price.get("egyptian_adult", {}).get("amount") == 0
            if "egyptian_adult" in ticket_price
            else None
        ),
        "child_price_available": any(key.endswith("_child") for key in ticket_price),
        "coordinates_estimated": coordinates_status.casefold() in {"estimated", "approximate"},
        "duration_below_90": average_visit is not None and average_visit < 90,
        "verification_status": verification_status,
    }

    metadata = {
        "dataset": {
            "project": (dataset_meta or {}).get("project"),
            "version": (dataset_meta or {}).get("version"),
            "source_file": source_file,
            "source_sha256": source_sha256,
            "import_batch_id": batch_id,
        },
        "provenance": {
            "source": _text(raw.get("source")),
            "last_verified": _text(raw.get("last_verified")),
            "last_updated": _text(raw.get("last_updated")),
            "verification_status": verification_status,
            "coordinates_verification_status": coordinates_status,
            "data_quality": raw.get("data_quality"),
        },
        "raw": {
            "place_id": place_id,
            "id": legacy_id,
            "name_en": _text(raw.get("name_en")),
            "name_ar": name_ar,
            "city": city,
            "category": raw_category,
            "address": _text(raw.get("address")),
            "coordinates": raw.get("coordinates"),
            "recommended_duration_minutes": raw.get("recommended_duration_minutes"),
            "prices": raw.get("prices"),
            "opening_hours": raw.get("opening_hours"),
        },
        "normalization": {
            "price_status": price_status,
            "price_selection": price_selection,
            "hours_status": hours_status,
            "hours_parse": hours_parse,
            "source_record_sha256": _canonical_hash(raw),
            "warnings": warnings,
        },
        "flags": flags,
        "city": _metadata_city(city),
    }

    return {
        "external_id": place_id,
        "name": name,
        "name_ar": name_ar,
        "description": _text(raw.get("description_en")) or _text(raw.get("description")),
        "description_ar": description_ar,
        "city": city,
        "address": _text(raw.get("address")),
        "category": {"main": category_main, "subcategories": []},
        "latitude": latitude,
        "longitude": longitude,
        "ticket_price": ticket_price,
        "opening_hours": opening_hours,
        "average_visit": average_visit,
        "documents": [],
        # Imported rows stay inactive until an explicit promotion step.
        "is_active": False,
        "place_metadata": metadata,
        "price_status": price_status,
        "hours_status": hours_status,
    }


def normalize_dataset(
    dataset: dict[str, Any],
    *,
    source_file: str | None = None,
    source_sha256: str | None = None,
    batch_id: str | None = None,
) -> NormalizationResult:
    if not isinstance(dataset, dict):
        raise NormalizationError("dataset root is not an object")
    raw_places = dataset.get("places")
    if not isinstance(raw_places, list):
        raise NormalizationError("dataset has no 'places' list")

    result = NormalizationResult()
    dataset_meta = dataset.get("_meta") if isinstance(dataset.get("_meta"), dict) else {}
    seen: set[str] = set()

    for index, raw in enumerate(raw_places):
        try:
            normalized = normalize_place(
                raw,
                dataset_meta=dataset_meta,
                source_file=source_file,
                source_sha256=source_sha256,
                batch_id=batch_id,
            )
        except NormalizationError as exc:
            result.errors.append({"index": index, "error": str(exc)})
            continue

        external_id = normalized["external_id"]
        if external_id in seen:
            result.errors.append(
                {"index": index, "external_id": external_id, "error": "duplicate external_id"}
            )
            continue
        seen.add(external_id)
        result.places.append(normalized)

    if not dataset_meta:
        result.global_warnings.append("Dataset _meta is missing.")
    if not result.places:
        result.global_warnings.append("No places were normalized.")

    return result
