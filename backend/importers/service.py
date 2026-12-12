"""Database-backed preview/approval/synchronization for dataset uploads.

The service is intentionally explicit:
  * preview never writes places or Chroma rows; it only records a review batch;
  * approval is the only path that creates or updates places;
  * conflicts default to keeping the existing value, so manually verified data
    is never silently overwritten;
  * Chroma synchronization is separate and retryable.
"""

from __future__ import annotations

import hashlib
import logging
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from importers.formats import IngestionFormatError, parse_dataset
from importers.ingestion import manual_verification_fields, plan_ingestion
from importers.normalize import NormalizationError, normalize_dataset
from importers.sync import PlaceChromaSync
from models.ingestion import IngestionBatch, IngestionItem
from models.place import Place

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _item_summary(item: IngestionItem) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "external_id": item.external_id,
        "name": item.name,
        "city": item.city,
        "action": item.action,
        "status": item.status,
        "existing_external_id": item.existing_external_id,
        "manual_verified": bool(item.manual_verified),
        "changes": _json_safe(item.changes or []),
        "conflicts": _json_safe(item.conflicts or []),
        "warnings": list(item.warnings or []),
        "error": item.error,
    }


def batch_summary(batch: IngestionBatch) -> dict[str, Any]:
    return {
        "batch_id": str(batch.id),
        "source_name": batch.source_name,
        "source_format": batch.source_format,
        "source_sha256": batch.source_sha256,
        "status": batch.status,
        "sync_status": batch.sync_status,
        "postgres_status": batch.postgres_status,
        "chroma_status": batch.chroma_status,
        "counts": _json_safe(batch.counts or {}),
        "created_by": batch.created_by,
        "created_at": _json_safe(batch.created_at),
        "approved_by": batch.approved_by,
        "approved_at": _json_safe(batch.approved_at),
        "applied_at": _json_safe(batch.applied_at),
        "sync_error": batch.sync_error,
        "retry_count": batch.retry_count,
    }


def batch_detail(db: Session, batch: IngestionBatch) -> dict[str, Any]:
    summary = batch_summary(batch)
    summary["report"] = _json_safe(batch.report or {})
    summary["items"] = [
        _item_summary(item)
        for item in db.query(IngestionItem)
        .filter(IngestionItem.batch_id == batch.id)
        .order_by(IngestionItem.external_id.asc())
        .all()
    ]
    return summary


def _dedupe_raw_places(dataset: dict[str, Any]) -> tuple[dict[str, Any], list[str], int]:
    """Drop repeated raw rows with the same external id before normalization.

    Name/city duplicates with different ids are handled by the planner, which
    can present them as reviewable duplicate items. Repeating the same external
    id inside one file is an upload artifact; it is skipped and reported.
    """
    raw_places = dataset.get("places")
    if not isinstance(raw_places, list):
        return dataset, [], 0

    seen: set[str] = set()
    kept: list[Any] = []
    warnings: list[str] = []
    skipped = 0
    for index, raw in enumerate(raw_places):
        key = ""
        if isinstance(raw, dict):
            key = str(raw.get("place_id") or raw.get("id") or "").strip()
        if key and key in seen:
            skipped += 1
            warnings.append(
                f"Duplicate record for external_id {key} at row {index + 1} inside the upload was ignored."
            )
            continue
        if key:
            seen.add(key)
        kept.append(raw)
    return {**dataset, "places": kept}, warnings, skipped


def _build_report(
    *,
    batch: IngestionBatch,
    result,
    plan: dict[str, Any],
    replay: bool,
) -> dict[str, Any]:
    items = plan["items"]
    warnings = list(dict.fromkeys([*result.global_warnings, *plan["warnings"]]))
    return {
        "mode": "preview",
        "idempotent_replay": replay,
        "source": {
            "name": batch.source_name,
            "format": batch.source_format,
            "sha256": batch.source_sha256,
        },
        "summary": {
            "places_in_source": len(result.places) + result.rejected,
            "places_normalized": len(result.places),
            "places_rejected": result.rejected,
            "counts": plan["counts"],
            "requires_review": plan["requires_review"],
        },
        "items": [
            {
                "external_id": item["external_id"],
                "name": item["name"],
                "city": item["city"],
                "action": item["action"],
                "existing_external_id": item["existing_external_id"],
                "manual_verified": item["manual_verified"],
                "changes": item["changes"],
                "conflicts": item["conflicts"],
                "warnings": item["warnings"],
            }
            for item in items
        ],
        "errors": _json_safe(result.errors),
        "warnings": warnings,
        "writes": {"places": 0, "chroma": 0},
    }


def create_preview(
    db: Session,
    *,
    filename: str,
    content: bytes,
    created_by: str | None,
) -> tuple[IngestionBatch, bool]:
    """Parse and plan an upload. Writes only the review batch/history rows."""
    digest = hashlib.sha256(content).hexdigest()
    existing = (
        db.query(IngestionBatch)
        .filter(IngestionBatch.batch_key == digest)
        .first()
    )
    if existing is not None:
        return existing, True

    batch_id = uuid4()
    batch = IngestionBatch(
        id=batch_id,
        source_name=filename,
        source_format=(filename.rsplit(".", 1)[-1] if "." in filename else "").lower(),
        source_sha256=digest,
        batch_key=digest,
        status="failed",
        counts={},
        report={},
        created_by=created_by,
    )

    duplicate_warnings: list[str] = []
    duplicate_rows = 0
    try:
        dataset = parse_dataset(filename, content)
        dataset, duplicate_warnings, duplicate_rows = _dedupe_raw_places(dataset)
        result = normalize_dataset(
            dataset,
            source_file=filename,
            source_sha256=digest,
            batch_id=str(batch_id),
        )
        result.global_warnings.extend(duplicate_warnings)
    except (IngestionFormatError, NormalizationError) as exc:
        batch.report = {
            "mode": "preview",
            "idempotent_replay": False,
            "source": {"name": filename, "format": batch.source_format, "sha256": digest},
            "summary": {"places_in_source": 0, "places_normalized": 0, "places_rejected": 0},
            "items": [],
            "errors": [{"error": str(exc)}],
            "warnings": [],
            "writes": {"places": 0, "chroma": 0},
        }
        db.add(batch)
        db.commit()
        return batch, False

    if result.errors:
        batch.report = {
            "mode": "preview",
            "idempotent_replay": False,
            "source": {"name": filename, "format": batch.source_format, "sha256": digest},
            "summary": {
                "places_in_source": len(result.places) + result.rejected,
                "places_normalized": len(result.places),
                "places_rejected": result.rejected,
            },
            "items": [],
            "errors": _json_safe(result.errors),
            "warnings": [*result.global_warnings, *duplicate_warnings],
            "writes": {"places": 0, "chroma": 0},
        }
        db.add(batch)
        db.commit()
        return batch, False

    existing_places = db.query(Place).all()
    plan = plan_ingestion(
        result.places,
        existing_places,
        batch_id=str(batch_id),
        source_sha256=digest,
    )
    if duplicate_rows:
        plan["counts"]["upload_duplicates"] = plan["counts"].get("upload_duplicates", 0) + duplicate_rows
    batch.status = "pending_review" if plan["requires_review"] else "previewed"
    batch.counts = plan["counts"]
    batch.report = _build_report(batch=batch, result=result, plan=plan, replay=False)
    db.add(batch)
    db.flush()

    for planned in plan["items"]:
        db.add(
            IngestionItem(
                id=uuid4(),
                batch_id=batch_id,
                external_id=planned["external_id"],
                name=planned["name"],
                city=planned["city"],
                action=planned["action"],
                status="pending",
                existing_place_id=planned["existing_place_id"],
                existing_external_id=planned["existing_external_id"],
                source_record_sha256=planned["source_record_sha256"],
                normalized=_json_safe(planned["normalized"]),
                changes=_json_safe(planned["changes"]),
                conflicts=_json_safe(planned["conflicts"]),
                warnings=list(planned["warnings"]),
                manual_verified=bool(planned["manual_verified"]),
            )
        )
    try:
        db.commit()
    except IntegrityError:
        # Two identical uploads raced. The unique batch_key guarantees one
        # durable history row; return it exactly as a normal replay would.
        db.rollback()
        existing = (
            db.query(IngestionBatch)
            .filter(IngestionBatch.batch_key == digest)
            .one_or_none()
        )
        if existing is None:
            raise
        return existing, True
    return batch, False


def _ingestion_metadata(normalized: dict[str, Any], *, batch: IngestionBatch, item: IngestionItem) -> dict[str, Any]:
    metadata = deepcopy(normalized.get("place_metadata") or {})
    dataset_meta = metadata.get("dataset")
    if not isinstance(dataset_meta, dict):
        dataset_meta = {}
    metadata["dataset"] = {
        **dataset_meta,
        "source_file": batch.source_name,
        "source_sha256": batch.source_sha256,
        "import_batch_id": str(batch.id),
    }
    metadata["ingestion"] = {
        "last_batch_id": str(batch.id),
        "last_source_sha256": batch.source_sha256,
        "last_record_sha256": item.source_record_sha256,
        "last_applied_at": _now().isoformat(),
        "source_name": batch.source_name,
        "source_format": batch.source_format,
    }
    return metadata


def _create_place(normalized: dict[str, Any], *, batch: IngestionBatch, item: IngestionItem) -> Place:
    return Place(
        id=uuid4(),
        external_id=normalized["external_id"],
        name=normalized["name"],
        name_ar=normalized.get("name_ar"),
        description=normalized.get("description"),
        description_ar=normalized.get("description_ar"),
        city=normalized["city"],
        address=normalized.get("address"),
        category=normalized.get("category") or {},
        latitude=normalized.get("latitude"),
        longitude=normalized.get("longitude"),
        ticket_price=normalized.get("ticket_price") or {},
        opening_hours=normalized.get("opening_hours") or {},
        average_visit=normalized.get("average_visit"),
        documents=[],
        # Imported records remain inactive until an explicit admin promotion.
        is_active=False,
        price_status=normalized.get("price_status") or "unknown",
        hours_status=normalized.get("hours_status") or "unknown",
        place_metadata=_ingestion_metadata(normalized, batch=batch, item=item),
    )


def _apply_update(
    place: Place,
    item: IngestionItem,
    *,
    batch: IngestionBatch,
    admin_id: str,
    item_decision: dict[str, Any],
) -> bool:
    normalized = item.normalized or {}
    resolutions = item_decision.get("resolutions") or {}
    verified_fields = manual_verification_fields(place.place_metadata)
    accepted: list[str] = []
    overrides: list[dict[str, Any]] = []

    for change in item.changes or []:
        field = change.get("field")
        if field not in normalized:
            continue
        default = "incoming" if change.get("kind") in {"safe_fill", "change"} else "existing"
        resolution = resolutions.get(field, default)
        if resolution != "incoming":
            continue
        before = getattr(place, field, None)
        value = normalized.get(field)
        setattr(place, field, value)
        accepted.append(field)
        if change.get("manual_verified") or field in verified_fields or "*" in verified_fields:
            overrides.append(
                {
                    "field": field,
                    "previous": _json_safe(before),
                    "approved_value": _json_safe(value),
                    "by": admin_id,
                    "at": _now().isoformat(),
                }
            )

    if "ticket_price" in accepted:
        place.ticket_price = normalized.get("ticket_price") or {}
        place.price_status = normalized.get("price_status") or place.price_status
    elif "price_status" in accepted:
        place.price_status = normalized.get("price_status") or place.price_status
    if "opening_hours" in accepted:
        place.opening_hours = normalized.get("opening_hours") or {}
        place.hours_status = normalized.get("hours_status") or place.hours_status
    elif "hours_status" in accepted:
        place.hours_status = normalized.get("hours_status") or place.hours_status

    metadata = deepcopy(place.place_metadata or {})
    existing_ingestion = metadata.get("ingestion")
    prior_overrides = (
        list(existing_ingestion.get("manual_overrides") or [])
        if isinstance(existing_ingestion, dict)
        else []
    )
    metadata["ingestion"] = _ingestion_metadata(normalized, batch=batch, item=item)["ingestion"]
    if prior_overrides or overrides:
        metadata["ingestion"]["manual_overrides"] = [*prior_overrides, *overrides]
    place.place_metadata = metadata
    return bool(accepted)


def run_sync(
    db: Session,
    batch: IngestionBatch,
    *,
    sync_client: PlaceChromaSync | Any | None = None,
) -> dict[str, Any]:
    """Synchronize approved places into the isolated dev Chroma collection."""
    all_items = (
        db.query(IngestionItem)
        .filter(IngestionItem.batch_id == batch.id)
        .all()
    )
    batch.postgres_status = (
        "partial" if any(item.status == "failed" for item in all_items) else "succeeded"
    )
    batch.sync_status = "pending"
    db.commit()

    items = [item for item in all_items if item.status == "applied"]
    external_ids = [item.external_id for item in items]
    records = (
        db.query(Place).filter(Place.external_id.in_(external_ids)).all()
        if external_ids
        else []
    )

    if not records:
        # Nothing was applied (for example, every conflict kept existing data).
        batch.chroma_status = "succeeded"
        batch.sync_status = "in_sync"
        batch.sync_error = None
        db.commit()
        return {"status": "in_sync", "indexed": 0, "collection": None}

    try:
        client = sync_client or PlaceChromaSync()
        result = client.sync(
            records,
            batch_id=str(batch.id),
            source_sha256=batch.source_sha256,
        )
        batch.chroma_status = "succeeded"
        batch.sync_status = "in_sync"
        batch.sync_error = None
        db.commit()
        return {"status": "in_sync", **(_json_safe(result) if isinstance(result, dict) else {})}
    except Exception as exc:  # recoverable: retry-sync re-runs the same stable IDs
        logger.exception("Chroma synchronization failed for batch %s", batch.id)
        batch.chroma_status = "failed"
        batch.sync_status = "failed"
        batch.sync_error = str(exc)[:1500]
        db.commit()
        return {"status": "failed", "error": str(exc)}


def approve_batch(
    db: Session,
    batch: IngestionBatch,
    *,
    admin_id: str,
    decisions: dict[str, Any] | None = None,
    sync_client: PlaceChromaSync | Any | None = None,
) -> tuple[IngestionBatch, dict[str, Any] | None]:
    """Apply approved changes. Idempotent once the batch is applied."""
    locked = (
        db.query(IngestionBatch)
        .filter(IngestionBatch.id == batch.id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    if locked is not None:
        batch = locked

    if batch.status == "applied":
        return batch, None
    if batch.status == "rejected":
        raise ValueError("Rejected batches cannot be approved.")
    if batch.status == "failed":
        raise ValueError("Failed batches cannot be approved; upload the dataset again.")

    decisions = decisions or {}
    items = (
        db.query(IngestionItem)
        .filter(IngestionItem.batch_id == batch.id)
        .order_by(IngestionItem.external_id.asc())
        .all()
    )

    try:
        for item in items:
            item_decision = decisions.get(item.external_id) or decisions.get(str(item.id)) or {}
            item.decision = _json_safe(item_decision)
            normalized = item.normalized or {}

            if item.action == "unchanged":
                item.status = "skipped"
                continue

            if item.action == "duplicate":
                if item_decision.get("accept_duplicate") is True:
                    place = _create_place(normalized, batch=batch, item=item)
                    db.add(place)
                    item.status = "applied"
                    item.existing_place_id = str(place.id)
                else:
                    item.status = "skipped"
                continue

            if item.action == "create":
                place = _create_place(normalized, batch=batch, item=item)
                db.add(place)
                item.status = "applied"
                item.existing_place_id = str(place.id)
                continue

            # update or conflict
            if not item.existing_place_id:
                item.status = "failed"
                item.error = "Existing place id is missing."
                continue
            place = db.get(Place, UUID(item.existing_place_id))
            if place is None:
                item.status = "failed"
                item.error = "Existing place was not found."
                continue
            applied = _apply_update(
                place,
                item,
                batch=batch,
                admin_id=admin_id,
                item_decision=item_decision,
            )
            item.status = "applied" if applied else "skipped"

        batch.status = "applied"
        batch.approved_by = admin_id
        batch.approved_at = _now()
        batch.applied_at = _now()
        batch.postgres_status = "succeeded"
        db.commit()
    except Exception as exc:
        db.rollback()
        batch.status = "failed"
        batch.sync_error = str(exc)[:1500]
        db.commit()
        raise

    sync_result = run_sync(db, batch, sync_client=sync_client)
    return batch, sync_result


def retry_sync(
    db: Session,
    batch: IngestionBatch,
    *,
    sync_client: PlaceChromaSync | Any | None = None,
) -> dict[str, Any]:
    if batch.status != "applied":
        raise ValueError("Only applied batches can be synchronized.")
    batch.retry_count = (batch.retry_count or 0) + 1
    db.commit()
    return run_sync(db, batch, sync_client=sync_client)


def reject_batch(db: Session, batch: IngestionBatch, *, admin_id: str) -> IngestionBatch:
    if batch.status == "applied":
        raise ValueError("Applied batches cannot be rejected.")
    batch.status = "rejected"
    batch.approved_by = admin_id
    batch.approved_at = _now()
    batch.report = {
        **(batch.report or {}),
        "rejected_by": admin_id,
        "rejected_at": _now().isoformat(),
    }
    db.commit()
    return batch
