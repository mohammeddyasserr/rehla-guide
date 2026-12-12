"""Parse uploaded tourism datasets into the raw shape consumed by normalize.py.

Supported formats:
  - JSON: the native RehlaAI dataset (``{"places": [...]}`` or a top-level list)
  - CSV: one place per row, with flat bilingual/price/hours columns
  - XLSX/XLSM: first worksheet, same column rules as CSV (optional openpyxl)

Parsing is pure and performs no database, storage, or Chroma writes. Missing
values stay missing; the parser never invents prices, coordinates, or hours.
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any, Iterable

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

VISITOR_FIELDS = (
    "egyptian_adult",
    "egyptian_child",
    "egyptian_student",
    "foreigner_adult",
    "foreigner_child",
    "foreigner_student",
)

SUPPORTED_EXTENSIONS = {".json", ".csv", ".xlsx", ".xlsm"}


class IngestionFormatError(ValueError):
    """The uploaded file cannot be parsed as a supported dataset."""


def _normalized_header(value: Any) -> str:
    text = str(value or "").strip().lower().lstrip("\ufeff")
    text = text.replace("-", "_").replace(" ", "_")
    return re.sub(r"_+", "_", text)


def _row_dict(headers: Iterable[Any], values: Iterable[Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for header, value in zip(headers, values):
        key = _normalized_header(header)
        if key:
            out[key] = value
    return out


def _pick(row: dict[str, Any], *aliases: str) -> Any:
    for alias in aliases:
        value = row.get(alias)
        if value is not None and str(value).strip() != "":
            return value
    return None


def _number_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _clock_text(value: Any) -> str:
    """Format Excel/CSV clock values as HH:MM without inventing precision."""
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%H:%M")
    text = str(value).strip()
    match = re.match(r"^(\d{1,2}:\d{2})(?::\d{2})?$", text)
    return match.group(1) if match else text


def _load_json_cell(value: Any, *, strict: bool = False) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    text = str(value).strip()
    if not text or text[0] not in "[{":
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        if strict:
            raise IngestionFormatError(f"Invalid JSON cell: {text[:80]!r}") from exc
        return None


def _coerce_ticket_price(raw_ticket_price: Any) -> dict[str, Any] | None:
    """Convert a normalized ticket_price dict into a raw ``prices`` block."""
    value = _load_json_cell(raw_ticket_price)
    if not isinstance(value, dict) or not value:
        return None
    currency = _pick({_normalized_header(k): v for k, v in value.items()}, "currency")
    tickets: dict[str, Any] = {"name": "Standard entry"}
    for key, price in value.items():
        if isinstance(price, dict):
            amount = _number_or_none(price.get("amount"))
            currency = currency or price.get("currency")
        else:
            amount = _number_or_none(price)
        if amount is not None and _normalized_header(key) in VISITOR_FIELDS:
            tickets[_normalized_header(key)] = amount
    if len(tickets) == 1:
        return None
    return {
        "currency": str(currency or "").upper(),
        "confidence": "known",
        "tickets": [tickets],
    }


def _coerce_hours(raw_hours: Any) -> dict[str, Any] | None:
    """Convert weekday hours into the raw daily_hours shape used by normalize."""
    value = _load_json_cell(raw_hours)
    if not isinstance(value, dict) or not value:
        return None
    if value.get("daily_hours") or value.get("confidence") or value.get("hours_type"):
        return value

    ranges: list[tuple[str, str]] = []
    for day in WEEKDAYS:
        entry = value.get(day)
        if isinstance(entry, dict):
            open_time = _clock_text(entry.get("open"))
            close_time = _clock_text(entry.get("close"))
            if open_time and close_time:
                ranges.append((open_time, close_time))
    if not ranges:
        return None
    unique = sorted(set(ranges))
    first_open, first_close = unique[0]
    result: dict[str, Any] = {
        "daily_hours": f"{first_open}-{first_close}",
        "confidence": "parsed",
        "hours_type": "parsed" if len(unique) == 1 else "variable",
        "closed_days": [],
    }
    if len(unique) > 1:
        result["notes"] = (
            "Uploaded weekday ranges differ; per-day precision was not preserved "
            f"by this format. Observed ranges: {', '.join(f'{a}-{b}' for a, b in unique)}"
        )
    return result


def _prices_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    prices = _load_json_cell(row.get("prices"), strict=True)
    if isinstance(prices, dict):
        return prices

    direct = _coerce_ticket_price(row.get("ticket_price"))
    if direct is not None:
        return direct

    ticket: dict[str, Any] = {"name": _pick(row, "ticket_name", "price_name") or "Standard entry"}
    for field_name in VISITOR_FIELDS:
        amount = _number_or_none(
            _pick(row, field_name, f"{field_name}_price", f"price_{field_name}")
        )
        if amount is not None:
            ticket[field_name] = amount
    if len(ticket) == 1:
        return None

    confidence = _pick(row, "price_status", "price_confidence", "prices_confidence")
    currency = _pick(row, "currency", "price_currency")
    return {
        "currency": str(currency or "").strip().upper(),
        "confidence": str(confidence or "unknown").strip().lower(),
        "tickets": [ticket],
        "source": _pick(row, "price_source", "source"),
        "checked_on": _pick(row, "price_checked_on", "checked_on"),
        "note": _pick(row, "price_note"),
    }


def _hours_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    hours = _load_json_cell(row.get("opening_hours"), strict=True)
    if isinstance(hours, dict) and hours:
        return _coerce_hours(hours)

    ranges: list[tuple[str, str]] = []
    for day in WEEKDAYS:
        open_time = _pick(row, f"{day}_open", f"{day}_from", f"open_{day}")
        close_time = _pick(row, f"{day}_close", f"{day}_to", f"close_{day}")
        if open_time and close_time:
            ranges.append((_clock_text(open_time), _clock_text(close_time)))
    if not ranges:
        daily = _pick(row, "daily_hours", "opening_hours_text", "hours")
        if daily:
            return {
                "daily_hours": str(daily).strip(),
                "confidence": str(_pick(row, "hours_confidence", "hours_status") or "unknown").strip().lower(),
                "hours_type": str(_pick(row, "hours_type") or "parsed").strip().lower(),
                "closed_days": [],
            }
        return None

    unique = sorted(set(ranges))
    first_open, first_close = unique[0]
    result = {
        "daily_hours": f"{first_open}-{first_close}",
        "confidence": str(_pick(row, "hours_confidence", "hours_status") or "parsed").strip().lower(),
        "hours_type": "parsed" if len(unique) == 1 else "variable",
        "closed_days": [],
        "notes": _pick(row, "hours_note"),
    }
    if len(unique) > 1:
        result["notes"] = (
            "Uploaded weekday ranges differ; per-day precision was not preserved "
            f"by this format. Observed ranges: {', '.join(f'{a}-{b}' for a, b in unique)}"
        )
    return result


def _row_to_place(row: dict[str, Any]) -> dict[str, Any]:
    place_id = _pick(row, "external_id", "place_id", "id")
    name = _pick(row, "name_en", "name", "place_name", "english_name")
    city = _pick(row, "city", "city_name")
    if place_id is None and name is None and city is None:
        return {}

    coordinates = _load_json_cell(row.get("coordinates"))
    if not isinstance(coordinates, dict):
        coordinates = {
            "lat": _pick(row, "latitude", "lat"),
            "lng": _pick(row, "longitude", "lng", "lon", "long"),
        }

    category = _load_json_cell(row.get("category"))
    if category is None:
        category = _pick(row, "category_main", "main_category", "category")

    record: dict[str, Any] = {
        "place_id": place_id,
        "name_en": name,
        "name_ar": _pick(row, "name_ar", "arabic_name"),
        "description_en": _pick(row, "description_en", "description", "summary"),
        "description_ar": _pick(row, "description_ar", "arabic_description"),
        "city": city,
        "address": _pick(row, "address", "location"),
        "category": category,
        "coordinates": coordinates,
        "recommended_duration_minutes": _pick(
            row, "recommended_duration_minutes", "average_visit", "duration_minutes", "duration"
        ),
        "source": _pick(row, "source", "data_source"),
        "last_verified": _pick(row, "last_verified"),
        "last_updated": _pick(row, "last_updated"),
        "verification_status": _pick(row, "verification_status"),
        "coordinates_verification_status": _pick(
            row, "coordinates_verification_status", "coordinate_confidence"
        ),
    }

    prices = _prices_from_row(row)
    if prices is not None:
        record["prices"] = prices
    hours = _hours_from_row(row)
    if hours is not None:
        record["opening_hours"] = hours
    return {key: value for key, value in record.items() if value is not None}


def _dataset_from_rows(rows: list[dict[str, Any]], *, source_name: str) -> dict[str, Any]:
    places = []
    for row in rows:
        record = _row_to_place(row)
        if record:
            places.append(record)
    return {
        "_meta": {
            "project": "Admin dataset upload",
            "version": None,
            "note": f"Parsed tabular upload: {source_name}",
        },
        "places": places,
    }


def _parse_csv(content: bytes) -> dict[str, Any]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise IngestionFormatError("CSV must be UTF-8 encoded.") from exc
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        raise IngestionFormatError("CSV file is empty.")
    headers = rows[0]
    parsed = [
        _row_dict(headers, values)
        for values in rows[1:]
        if any(str(value or "").strip() for value in values)
    ]
    if not parsed:
        raise IngestionFormatError("CSV file has no data rows.")
    return _dataset_from_rows(parsed, source_name="CSV")


def _parse_excel(content: bytes) -> dict[str, Any]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise IngestionFormatError(
            "Excel support requires the optional 'openpyxl' package. "
            "Install backend/requirements-ingestion.txt or upload CSV/JSON instead."
        ) from exc

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise IngestionFormatError(f"Excel workbook could not be read: {exc}") from exc

    sheet = workbook.active
    rows = sheet.iter_rows(values_only=True)
    try:
        headers = next(rows)
    except StopIteration as exc:
        raise IngestionFormatError("Excel workbook has no rows.") from exc

    parsed = []
    for values in rows:
        if not any(str(value or "").strip() for value in values):
            continue
        parsed.append(_row_dict(headers, values))
    workbook.close()
    if not parsed:
        raise IngestionFormatError("Excel workbook has no data rows.")
    return _dataset_from_rows(parsed, source_name="Excel")


def parse_dataset(filename: str, content: bytes) -> dict[str, Any]:
    """Parse a JSON/CSV/Excel upload and return a raw dataset dict."""
    if not content:
        raise IngestionFormatError("Uploaded file is empty.")
    suffix = Path(filename or "").suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise IngestionFormatError(
            f"Unsupported dataset format {suffix or '(none)'}. "
            "Use JSON, CSV, XLSX, or XLSM."
        )

    if suffix == ".json":
        try:
            payload = json.loads(content.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IngestionFormatError(f"Dataset is not valid UTF-8 JSON: {exc}") from exc
        if isinstance(payload, list):
            payload = {
                "_meta": {"project": "Admin JSON upload", "version": None},
                "places": payload,
            }
        if not isinstance(payload, dict) or not isinstance(payload.get("places"), list):
            raise IngestionFormatError("JSON dataset must be a list or an object with a 'places' list.")
        return payload

    if suffix == ".csv":
        return _parse_csv(content)
    return _parse_excel(content)
