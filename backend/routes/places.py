import logging
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4
from typing import Annotated, Literal
from pydantic import WithJsonSchema

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from database import get_db
from importers.ingestion import COMPARED_FIELDS
from models.place import Place
from rag.ingestion.indexer import KBIndexer
from rag.ingestion.loader import PDFFile, delete_pdf, download_pdf, upload_pdf
from services.auth import AuthenticatedUser, require_app_role


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/places", tags=["admin places"])
require_admin = require_app_role("admin")

# A single knowledge-base PDF must fit in memory for extraction/indexing.
# Keep this explicit so oversized uploads fail before any storage/index write.
MAX_PDF_BYTES = 25 * 1024 * 1024

_WEEKDAYS = {
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
}

PDFUploadFile = Annotated[
    UploadFile,
    WithJsonSchema({
        "type": "string",
        "format": "binary"
    })
]

class CategoryPayload(BaseModel):
    main: str = Field(min_length=1, max_length=100)
    subcategories: list[str] = Field(default_factory=list, max_length=30)


class PricePayload(BaseModel):
    amount: float = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)


class HoursPayload(BaseModel):
    open: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    close: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")


PriceStatus = Literal[
    "known",
    "foreigner_only",
    "free",
    "free_unconfirmed",
    "unavailable",
    "conflicting",
    "unknown",
]
HoursStatus = Literal[
    "parsed",
    "derived",
    "verified",
    "conditional",
    "trip_based",
    "conflicting",
    "unknown",
]


class PlacePayload(BaseModel):
    external_id: str | None = Field(default=None, min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=200)
    name_ar: str | None = Field(default=None, max_length=200)
    description: str | None = None
    description_ar: str | None = None
    city: str = Field(min_length=1, max_length=100)
    address: str | None = None
    category: CategoryPayload
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    ticket_price: dict[str, PricePayload] = Field(default_factory=dict)
    opening_hours: dict[str, HoursPayload] = Field(default_factory=dict)
    is_active: bool = True
    average_visit: int | None = Field(default=None, gt=0)
    price_status: PriceStatus = "unknown"
    hours_status: HoursStatus = "unknown"

    @model_validator(mode="after")
    def validate_opening_days(self) -> "PlacePayload":
        invalid_days = set(self.opening_hours) - _WEEKDAYS
        if invalid_days:
            raise ValueError(f"Invalid opening_hours day(s): {', '.join(sorted(invalid_days))}.")
        if self.external_id is not None and not self.external_id.strip():
            raise ValueError("external_id cannot be blank.")
        return self


class PlaceCreatedResponse(BaseModel):
    id: str
    external_id: str
    name: str
    city: str
    documents: list[str]


class PlaceResponse(PlaceCreatedResponse):
    name_ar: str | None = None
    description: str | None = None
    description_ar: str | None = None
    address: str | None = None
    category: dict[str, object]
    latitude: float | None = None
    longitude: float | None = None
    ticket_price: dict[str, object]
    opening_hours: dict[str, object]
    is_active: bool
    average_visit: int | None = None
    price_status: PriceStatus
    hours_status: HoursStatus


class PlaceSummaryResponse(BaseModel):
    id: str
    name: str
    city: str


class VerifyPlacePayload(BaseModel):
    fields: list[str] = Field(default_factory=list, max_length=30)
    verified: bool = True


class PlaceUpdatePayload(BaseModel):
    external_id: str | None = Field(default=None, min_length=1, max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    name_ar: str | None = Field(default=None, max_length=200)
    description: str | None = None
    description_ar: str | None = None
    city: str | None = Field(default=None, min_length=1, max_length=100)
    address: str | None = None
    category: CategoryPayload | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    ticket_price: dict[str, PricePayload] | None = None
    opening_hours: dict[str, HoursPayload] | None = None
    is_active: bool | None = None
    average_visit: int | None = Field(default=None, gt=0)
    price_status: PriceStatus | None = None
    hours_status: HoursStatus | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> "PlaceUpdatePayload":
        for field_name in (
            "external_id",
            "name",
            "city",
            "category",
            "ticket_price",
            "opening_hours",
            "is_active",
            "price_status",
            "hours_status",
        ):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        if self.external_id is not None and not self.external_id.strip():
            raise ValueError("external_id cannot be blank.")
        if self.opening_hours is not None:
            invalid_days = set(self.opening_hours) - _WEEKDAYS
            if invalid_days:
                raise ValueError(f"Invalid opening_hours day(s): {', '.join(sorted(invalid_days))}.")
        return self


@router.post("", response_model=PlaceCreatedResponse, status_code=status.HTTP_201_CREATED)
def create_place(
    payload: PlacePayload,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> PlaceCreatedResponse:
    place_id = uuid4()
    external_id = (payload.external_id or "").strip() or f"admin:{place_id}"
    place = Place(
        id=place_id,
        external_id=external_id,
        name=payload.name.strip(),
        name_ar=payload.name_ar,
        description=payload.description,
        description_ar=payload.description_ar,
        city=payload.city.strip(),
        address=payload.address,
        category=payload.category.model_dump(mode="json"),
        latitude=payload.latitude,
        longitude=payload.longitude,
        ticket_price={key: price.model_dump(mode="json") for key, price in payload.ticket_price.items()},
        opening_hours={key: hours.model_dump(mode="json") for key, hours in payload.opening_hours.items()},
        is_active=payload.is_active,
        average_visit=payload.average_visit,
        place_metadata={},
        price_status=payload.price_status,
        hours_status=payload.hours_status,
        documents=[],
    )
    try:
        db.add(place)
        db.commit()
        return PlaceCreatedResponse(
            id=str(place_id),
            external_id=external_id,
            name=place.name,
            city=place.city,
            documents=[],
        )
    except Exception as exc:
        db.rollback()
        logger.exception("Place creation failed for %s", place_id)
        raise HTTPException(status_code=500, detail="Could not create place.") from exc


@router.post("/{place_id}/documents", status_code=status.HTTP_201_CREATED)
async def upload_place_documents(
    place_id: UUID,
    request: Request,
    files: list[PDFUploadFile] = File(...),
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, object]:
    place = db.get(Place, place_id)
    if place is None:
        raise HTTPException(status_code=404, detail="Place was not found.")

    if not files:
        raise HTTPException(status_code=422, detail="Upload at least one PDF file.")

    validated_files: list[tuple[str, bytes]] = []
    existing_names = {Path(document).name for document in (place.documents or [])}
    request_names: set[str] = set()

    for file in files:
        if not file.filename:
            raise HTTPException(status_code=422, detail="Every uploaded file must have a filename.")

        filename = Path(file.filename).name

        if not filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail=f"Only PDF files are allowed: {filename}")

        if filename in existing_names or filename in request_names:
            raise HTTPException(
                status_code=409,
                detail=f"A document named {filename} already exists for this place."
            )

        request_names.add(filename)

        try:
            content = await file.read(MAX_PDF_BYTES + 1)
        except Exception as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Could not read uploaded file: {filename}"
            ) from exc

        if len(content) > MAX_PDF_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"PDF exceeds the {MAX_PDF_BYTES // (1024 * 1024)} MB limit: {filename}",
            )

        if not content.startswith(b"%PDF"):
            raise HTTPException(status_code=422, detail=f"Invalid PDF file: {filename}")

        validated_files.append((filename, content))

    indexer = KBIndexer(embedder=request.app.state.global_embedder)

    attempted_sources: list[tuple[str, str]] = []
    uploaded_names: list[str] = []
    indexed_chunks = 0

    try:
        for filename, content in validated_files:
            source_path = f"places/{place_id}/{filename}"
            encoded_path = quote(source_path, safe="/")

            attempted_sources.append((source_path, encoded_path))

            await run_in_threadpool(upload_pdf, source_path, content)
            uploaded_names.append(filename)

            stats = await run_in_threadpool(
                indexer.build,
                PDFFile(name=source_path, path=source_path, content=content),
            )

            if stats.total_docs == 0 or stats.embedded_docs == 0:
                raise RuntimeError(f"Indexing produced no chunks for {filename}.")

            indexed_chunks += stats.embedded_docs

        place.documents = [*(place.documents or []), *uploaded_names]

        response = {
            "place_id": str(place_id),
            "documents": place.documents,
            "uploaded_files": len(uploaded_names),
            "indexed_chunks": indexed_chunks,
        }

        db.commit()
        return response

    except Exception as exc:
        db.rollback()

        cleanup_errors: list[str] = []

        for source_path, encoded_path in reversed(attempted_sources):
            try:
                await run_in_threadpool(indexer.delete_source, source_path)
            except Exception as cleanup_exc:
                cleanup_errors.append(f"index cleanup: {cleanup_exc}")

            try:
                await run_in_threadpool(delete_pdf, encoded_path)
            except Exception as cleanup_exc:
                cleanup_errors.append(f"storage cleanup: {cleanup_exc}")

        if cleanup_errors:
            logger.error(
                "Place document upload compensation failed: %s",
                "; ".join(cleanup_errors)
            )

        logger.exception("Document upload failed for place %s", place_id)

        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Document upload failed; rollback was attempted for the database, uploads, and indexes.",
        ) from exc


def _place_response(place: Place) -> PlaceResponse:
    return PlaceResponse(
        id=str(place.id),
        external_id=place.external_id,
        name=place.name,
        name_ar=place.name_ar,
        description=place.description,
        description_ar=place.description_ar,
        city=place.city,
        address=place.address,
        category=place.category or {},
        latitude=place.latitude,
        longitude=place.longitude,
        ticket_price=place.ticket_price or {},
        opening_hours=place.opening_hours or {},
        is_active=place.is_active,
        average_visit=place.average_visit,
        price_status=place.price_status,
        hours_status=place.hours_status,
        documents=place.documents or [],
    )


def _get_place_or_404(db: Session, place_id: UUID) -> Place:
    place = db.get(Place, place_id)
    if place is None:
        raise HTTPException(status_code=404, detail="Place was not found.")
    return place


@router.get("", response_model=list[PlaceSummaryResponse])
def list_places(
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> list[PlaceSummaryResponse]:
    places = db.query(Place).order_by(Place.name.asc()).all()
    return [
        PlaceSummaryResponse(id=str(place.id), name=place.name, city=place.city)
        for place in places
    ]


def _document_source(place_id: UUID, stored_name: str) -> str:
    if stored_name.startswith(f"places/{place_id}/"):
        return stored_name
    return f"places/{place_id}/{Path(stored_name).name}"


def _remove_external_documents(
    place: Place,
    stored_names: list[str],
    indexer: KBIndexer,
) -> tuple[dict[str, bytes], set[str], set[str]]:
    """Remove document indexes/files and return backup state for recovery."""
    backups: dict[str, bytes] = {}
    source_paths = {stored_name: _document_source(place.id, stored_name) for stored_name in stored_names}

    try:
        for source_path in source_paths.values():
            backups[source_path] = download_pdf(source_path).content
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not read the place documents before deletion.") from exc

    removed_from_storage: set[str] = set()
    attempted_index_removals: set[str] = set()
    try:
        for source_path in source_paths.values():
            attempted_index_removals.add(source_path)
            indexer.delete_source(source_path)
            delete_pdf(quote(source_path, safe="/"))
            removed_from_storage.add(source_path)
    except Exception as exc:
        _restore_external_documents(backups, removed_from_storage, attempted_index_removals, indexer)
        raise HTTPException(
            status_code=502,
            detail="Document deletion failed; restoring removed files and index entries was attempted.",
        ) from exc

    return backups, removed_from_storage, attempted_index_removals


def _restore_external_documents(
    backups: dict[str, bytes],
    removed_from_storage: set[str],
    attempted_index_removals: set[str],
    indexer: KBIndexer,
) -> None:
    restore_errors: list[str] = []
    for source_path, content in backups.items():
        if source_path in removed_from_storage:
            try:
                upload_pdf(source_path, content)
            except Exception as restore_exc:
                restore_errors.append(f"storage restore for {source_path}: {restore_exc}")
        if source_path in attempted_index_removals:
            try:
                indexer.build(PDFFile(name=source_path, path=source_path, content=content))
            except Exception as restore_exc:
                restore_errors.append(f"index restore for {source_path}: {restore_exc}")
    if restore_errors:
        logger.error("Document deletion recovery failed: %s", "; ".join(restore_errors))


@router.get("/{place_id}", response_model=PlaceResponse)
def get_place(
    place_id: UUID,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> PlaceResponse:
    return _place_response(_get_place_or_404(db, place_id))


@router.post("/{place_id}/verify")
def verify_place(
    place_id: UUID,
    payload: VerifyPlacePayload,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, object]:
    """Mark all or selected fields as manually verified.

    Dataset ingestion treats verified fields as protected: it flags conflicts
    instead of overwriting them, and only an explicit administrator resolution
    can replace the value (with an audit entry).
    """
    place = _get_place_or_404(db, place_id)
    invalid = set(payload.fields) - set(COMPARED_FIELDS)
    if invalid:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown verification field(s): {', '.join(sorted(invalid))}.",
        )

    metadata = deepcopy(place.place_metadata or {})
    existing_verified = metadata.get("verified_fields")
    verified_fields = set(existing_verified) if isinstance(existing_verified, list) else set()
    if payload.verified:
        metadata["manual_verified"] = True
        verified_fields.update(payload.fields)
        metadata["verified_fields"] = sorted(verified_fields)
        metadata["verification"] = {
            **(metadata.get("verification") if isinstance(metadata.get("verification"), dict) else {}),
            "manual": True,
            "by": str(admin.user_id),
            "at": datetime.now(timezone.utc).isoformat(),
            "fields": sorted(verified_fields),
        }
    else:
        if payload.fields:
            verified_fields.difference_update(payload.fields)
        else:
            verified_fields.clear()
        metadata["verified_fields"] = sorted(verified_fields)
        if not verified_fields:
            metadata.pop("manual_verified", None)
            metadata.pop("verification", None)
            metadata.pop("verified_fields", None)

    place.place_metadata = metadata
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not record verification.") from exc
    return {
        "place_id": str(place_id),
        "manual_verified": bool(metadata.get("manual_verified")),
        "verified_fields": sorted(metadata.get("verified_fields") or []),
    }


@router.patch("/{place_id}", response_model=PlaceResponse)
def update_place(
    place_id: UUID,
    payload: PlaceUpdatePayload,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> PlaceResponse:
    place = _get_place_or_404(db, place_id)
    changes = payload.model_dump(exclude_unset=True, mode="json")
    if not changes:
        raise HTTPException(status_code=422, detail="Provide at least one place field to update.")

    for field_name, value in changes.items():
        if field_name in ("external_id", "name", "city") and isinstance(value, str):
            value = value.strip()
        setattr(place, field_name, value)

    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not update place.") from exc
    return _place_response(place)


@router.delete("/{place_id}/documents/{filename}")
def delete_place_document(
    place_id: UUID,
    filename: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, object]:
    place = _get_place_or_404(db, place_id)
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Provide only the document filename.")

    stored_name = next(
        (name for name in (place.documents or []) if Path(name).name == safe_filename),
        None,
    )
    if stored_name is None:
        raise HTTPException(status_code=404, detail="Document was not found for this place.")

    indexer = KBIndexer(embedder=request.app.state.global_embedder)
    _delete_documents_with_rollback(place, [stored_name], db, indexer)
    return {"place_id": str(place_id), "deleted_document": safe_filename}


@router.delete("/{place_id}")
def delete_place(
    place_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, str]:
    place = _get_place_or_404(db, place_id)
    stored_names = list(place.documents or [])

    try:
        db.delete(place)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not delete place.") from exc

    if stored_names:
        try:
            indexer = KBIndexer(embedder=request.app.state.global_embedder)
            _remove_external_documents(place, stored_names, indexer)
        except HTTPException as exc:
            raise HTTPException(
                status_code=502,
                detail="Place was deleted, but some documents could not be removed from Storage or the index.",
            ) from exc

    return {"id": str(place_id), "status": "deleted"}


def _delete_documents_with_rollback(
    place: Place,
    stored_names: list[str],
    db: Session,
    indexer: KBIndexer,
) -> None:
    backups, removed_from_storage, attempted_index_removals = _remove_external_documents(
        place, stored_names, indexer
    )
    removed_names = {Path(name).name for name in stored_names}
    place.documents = [
        name
        for name in (place.documents or [])
        if Path(name).name not in removed_names
    ]
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        _restore_external_documents(
            backups,
            removed_from_storage,
            attempted_index_removals,
            indexer,
        )
        raise HTTPException(status_code=500, detail="Could not update place document records.") from exc
