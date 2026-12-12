"""Admin endpoints for continuous tourism-dataset ingestion.

All endpoints require the verified admin role. Preview is non-destructive with
respect to places: it records history and a review plan only. Approval is the
single path that writes places, and synchronization is tracked/retryable.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from database import get_db
from importers.formats import SUPPORTED_EXTENSIONS
from importers.service import (
    approve_batch,
    batch_detail,
    batch_summary,
    create_preview,
    reject_batch,
    retry_sync,
)
from models.ingestion import IngestionBatch
from services.auth import AuthenticatedUser, require_app_role

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/ingestion", tags=["admin ingestion"])
require_admin = require_app_role("admin")

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class ApprovePayload(BaseModel):
    decisions: dict[str, dict[str, Any]] = Field(default_factory=dict)


def _get_batch_or_404(db: Session, batch_id: UUID) -> IngestionBatch:
    batch = db.get(IngestionBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Ingestion batch was not found.")
    return batch


def _sync_client(request: Request) -> Any | None:
    return getattr(request.app.state, "ingestion_sync_client", None)


@router.post("/preview", status_code=status.HTTP_201_CREATED)
async def preview_dataset(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    filename = file.filename or ""
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail="Unsupported dataset format. Upload JSON, CSV, XLSX, or XLSM.",
        )

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Dataset exceeds the 25 MB upload limit.")

    batch, replay = await run_in_threadpool(
        create_preview,
        db,
        filename=filename,
        content=content,
        created_by=str(admin.user_id),
    )
    detail = batch_detail(db, batch)
    detail["idempotent_replay"] = replay
    return detail


@router.get("/batches")
def list_batches(
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    batch_status: str | None = Query(default=None, alias="status"),
) -> list[dict[str, Any]]:
    query = db.query(IngestionBatch)
    if batch_status:
        query = query.filter(IngestionBatch.status == batch_status)
    rows = (
        query.order_by(IngestionBatch.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return [batch_summary(batch) for batch in rows]


@router.get("/batches/{batch_id}")
def get_batch(
    batch_id: UUID,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    return batch_detail(db, _get_batch_or_404(db, batch_id))


@router.post("/batches/{batch_id}/approve")
def approve(
    request: Request,
    batch_id: UUID,
    payload: ApprovePayload | None = None,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    batch = _get_batch_or_404(db, batch_id)
    try:
        batch, sync_result = approve_batch(
            db,
            batch,
            admin_id=str(admin.user_id),
            decisions=(payload.decisions if payload else {}),
            sync_client=_sync_client(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Ingestion approval failed for batch %s", batch_id)
        raise HTTPException(status_code=500, detail="Approval failed; no partial place write was kept.") from exc

    detail = batch_detail(db, batch)
    detail["sync_result"] = sync_result
    return detail


@router.post("/batches/{batch_id}/retry-sync")
def retry_batch_sync(
    request: Request,
    batch_id: UUID,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    batch = _get_batch_or_404(db, batch_id)
    try:
        sync_result = retry_sync(db, batch, sync_client=_sync_client(request))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    detail = batch_detail(db, batch)
    detail["sync_result"] = sync_result
    return detail


@router.post("/batches/{batch_id}/reject")
def reject(
    batch_id: UUID,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    batch = _get_batch_or_404(db, batch_id)
    try:
        batch = reject_batch(db, batch, admin_id=str(admin.user_id))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return batch_detail(db, batch)
