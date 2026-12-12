"""Pure ingestion planning: deduplication, field diffs, and conflict flags.

No database, filesystem, storage, or Chroma access happens here. The planner
takes normalized incoming places plus a snapshot of existing places and returns
a reviewable plan. Applying that plan is done explicitly by the ingestion
service after administrator approval.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

# Fields whose disagreement must always be reviewed by a human.
PROTECTED_FIELDS = {
    "ticket_price",
    "opening_hours",
    "latitude",
    "longitude",
    "description",
    "description_ar",
    "price_status",
    "hours_status",
}

COMPARED_FIELDS = (
    "name",
    "name_ar",
    "description",
    "description_ar",
    "city",
    "address",
    "category",
    "latitude",
    "longitude",
    "ticket_price",
    "opening_hours",
    "average_visit",
    "price_status",
    "hours_status",
)

_PRICE_FIELDS = {"ticket_price", "price_status"}
_HOURS_FIELDS = {"opening_hours", "hours_status"}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == {} or value == []


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_match_text(value: Any) -> str:
    """Case/diacritic/punctuation-insensitive key for duplicate detection."""
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^\w\u0600-\u06ff]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def name_city_key(name: Any, city: Any) -> tuple[str, str]:
    return normalize_match_text(name), normalize_match_text(city)


def _place_value(place: Any, field: str) -> Any:
    if isinstance(place, dict):
        if field == "place_metadata":
            return place.get("place_metadata")
        return place.get(field)
    if field == "place_metadata":
        return getattr(place, "place_metadata", None)
    return getattr(place, field, None)


def manual_verification_fields(metadata: Any) -> set[str]:
    """Return verified fields, or ``{'*'}`` when the whole record is verified.

    An explicit field list always wins. That matters because a place can be
    partially verified (for example only ``ticket_price``) while still carrying
    the top-level ``manual_verified`` marker.
    """
    if not isinstance(metadata, dict):
        return set()

    explicit: set[str] = set()
    verification = metadata.get("verification")
    if isinstance(verification, dict) and verification.get("manual") is True:
        verified = verification.get("fields")
        if isinstance(verified, list):
            explicit.update(str(field) for field in verified)

    verified_fields = metadata.get("verified_fields")
    if isinstance(verified_fields, list):
        explicit.update(str(field) for field in verified_fields)

    if explicit:
        return explicit

    if metadata.get("manual_verified") is True:
        return {"*"}
    if isinstance(verification, dict) and verification.get("manual") is True:
        return {"*"}
    return set()


def _is_verified(field: str, verified_fields: set[str]) -> bool:
    return "*" in verified_fields or field in verified_fields


def _values_equal(field: str, left: Any, right: Any) -> bool:
    if field in {"latitude", "longitude"}:
        if left is None or right is None:
            return left is right
        try:
            return abs(float(left) - float(right)) <= 1e-6
        except (TypeError, ValueError):
            return False
    if isinstance(left, str) and isinstance(right, str):
        return left.strip() == right.strip()
    return _canonical(left) == _canonical(right)


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _conflict_kind(field: str) -> str:
    if field in _PRICE_FIELDS:
        return "price_conflict"
    if field in _HOURS_FIELDS:
        return "hours_conflict"
    if field in {"latitude", "longitude"}:
        return "coordinates_conflict"
    if field in {"description", "description_ar"}:
        return "description_conflict"
    return "field_conflict"


def _diff_place(
    incoming: dict[str, Any],
    existing: Any,
    *,
    verified_fields: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    changes: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    warnings: list[str] = []

    for field in COMPARED_FIELDS:
        incoming_value = incoming.get(field)
        existing_value = _place_value(existing, field)
        if _values_equal(field, existing_value, incoming_value):
            continue

        if _is_empty(incoming_value):
            warnings.append(f"Incoming {field} is empty and was not applied over existing data.")
            continue

        if _is_empty(existing_value):
            kind = "safe_fill"
        else:
            kind = "conflict" if field in PROTECTED_FIELDS else "change"

        verified = _is_verified(field, verified_fields)
        if verified and kind != "safe_fill":
            kind = "conflict"
        # A price (or hours) value and its confidence status are one unit, but
        # price verification must not protect unrelated hours and vice versa.
        if field in _PRICE_FIELDS:
            verified = verified or bool(verified_fields & {"*", "ticket_price"})
        elif field in _HOURS_FIELDS:
            verified = verified or bool(verified_fields & {"*", "opening_hours"})

        change = {
            "field": field,
            "existing": _json_safe(existing_value),
            "incoming": _json_safe(incoming_value),
            "kind": kind,
            "protected": field in PROTECTED_FIELDS,
            "manual_verified": verified,
        }
        changes.append(change)
        if kind == "conflict":
            conflicts.append(
                {
                    **change,
                    "type": "manual_verification" if verified else _conflict_kind(field),
                    "resolution_required": True,
                }
            )

    return changes, conflicts, warnings


def _source_record_hash(place: dict[str, Any]) -> str:
    return str((place.get("place_metadata") or {}).get("normalization", {}).get("source_record_sha256") or "")


def plan_ingestion(
    incoming_places: list[dict[str, Any]],
    existing_places: list[Any],
    *,
    batch_id: str,
    source_sha256: str,
) -> dict[str, Any]:
    """Build a deduplicated, conflict-aware plan without writing anything."""
    by_external = {}
    by_name_city = {}
    for place in existing_places:
        external_id = _text(_place_value(place, "external_id"))
        if external_id:
            by_external[external_id] = place
        key = name_city_key(_place_value(place, "name"), _place_value(place, "city"))
        if all(key):
            by_name_city.setdefault(key, place)

    seen_external: dict[str, dict[str, Any]] = {}
    seen_name_city: dict[tuple[str, str], dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    upload_duplicates = 0

    for incoming in incoming_places:
        external_id = _text(incoming.get("external_id"))
        name = _text(incoming.get("name"))
        city = _text(incoming.get("city"))
        if not external_id:
            upload_duplicates += 1
            continue

        record_hash = _source_record_hash(incoming)
        warnings: list[str] = list(
            ((incoming.get("place_metadata") or {}).get("normalization") or {}).get("warnings") or []
        )
        key = name_city_key(name, city)
        existing = by_external.get(external_id)
        duplicate_of = None
        if existing is None and all(key):
            existing = by_name_city.get(key)
            if existing is not None:
                duplicate_of = _text(_place_value(existing, "external_id"))

        # Duplicate rows inside the same upload (same external id, or same
        # normalized name+city with a different id) are detected and skipped.
        prior = seen_external.get(external_id)
        if prior is not None:
            upload_duplicates += 1
            prior.setdefault("warnings", []).append(
                f"Duplicate record for external_id {external_id} inside the upload was ignored."
            )
            continue
        if duplicate_of is None and all(key):
            prior = seen_name_city.get(key)
            if prior is not None:
                duplicate_of = str(prior.get("external_id"))

        if duplicate_of is not None:
            conflict = {
                "field": "name/city",
                "existing": duplicate_of,
                "incoming": external_id,
                "kind": "conflict",
                "protected": True,
                "manual_verified": False,
                "type": "duplicate_place",
                "resolution_required": True,
            }
            item = {
                "external_id": external_id,
                "name": name,
                "city": city,
                "source_record_sha256": record_hash,
                "action": "duplicate",
                "existing_place_id": str(_place_value(existing, "id") or "") or None,
                "existing_external_id": duplicate_of,
                "normalized": _json_safe(incoming),
                "changes": [],
                "conflicts": [conflict],
                "warnings": [
                    *warnings,
                    f"Possible duplicate of existing place {duplicate_of}; review before importing.",
                ],
                "manual_verified": False,
            }
            items.append(item)
            seen_external[external_id] = item
            if all(key):
                seen_name_city.setdefault(key, item)
            continue

        if existing is None:
            item = {
                "external_id": external_id,
                "name": name,
                "city": city,
                "source_record_sha256": record_hash,
                "action": "create",
                "existing_place_id": None,
                "existing_external_id": None,
                "normalized": _json_safe(incoming),
                "changes": [],
                "conflicts": [],
                "warnings": warnings,
                "manual_verified": False,
            }
        else:
            metadata = _place_value(existing, "place_metadata") or {}
            verified_fields = manual_verification_fields(metadata)
            changes, conflicts, diff_warnings = _diff_place(
                incoming, existing, verified_fields=verified_fields
            )
            if not changes:
                action = "unchanged"
                diff_warnings.append("Record is already up to date; no write is needed.")
            elif conflicts:
                action = "conflict"
            else:
                action = "update"
            item = {
                "external_id": external_id,
                "name": name,
                "city": city,
                "source_record_sha256": record_hash,
                "action": action,
                "existing_place_id": str(_place_value(existing, "id") or "") or None,
                "existing_external_id": _text(_place_value(existing, "external_id")),
                "normalized": _json_safe(incoming),
                "changes": changes,
                "conflicts": conflicts,
                "warnings": [*warnings, *diff_warnings],
                "manual_verified": any(change["manual_verified"] for change in conflicts),
            }

        items.append(item)
        seen_external[external_id] = item
        if all(key):
            seen_name_city.setdefault(key, item)

    counts = {
        "total": len(items),
        "create": sum(1 for item in items if item["action"] == "create"),
        "update": sum(1 for item in items if item["action"] == "update"),
        "unchanged": sum(1 for item in items if item["action"] == "unchanged"),
        "duplicate": sum(1 for item in items if item["action"] == "duplicate"),
        "conflict": sum(1 for item in items if item["action"] == "conflict"),
        "upload_duplicates": upload_duplicates,
        "conflicts": sum(len(item["conflicts"]) for item in items),
        "manual_verified_conflicts": sum(
            1
            for item in items
            for conflict in item["conflicts"]
            if conflict.get("manual_verified")
        ),
    }
    return {
        "batch_id": batch_id,
        "source_sha256": source_sha256,
        "items": items,
        "counts": counts,
        "requires_review": any(item["conflicts"] for item in items),
        "warnings": [
            warning for item in items for warning in item["warnings"]
        ],
    }
