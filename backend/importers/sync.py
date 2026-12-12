"""Isolated development Chroma synchronization for approved dataset imports.

The structured facts always live in PostgreSQL. This module mirrors descriptive
place text into an explicitly isolated development collection so retrieval can
see newly approved places without touching a production collection.

Environment variables
---------------------
REHLA_INGESTION_CHROMA_DIR         Local persistence directory for the dev index.
REHLA_INGESTION_CHROMA_COLLECTION  Collection name (default: rehlaai_ingestion_dev).
REHLA_RAG_CHROMA_DIR               Shared retrieval corpus directory. Used as the
                                   fallback so ingestion and the agent read the
                                   same staging copy.
REHLA_RAG_COLLECTION               Shared retrieval collection. Used as the
                                   fallback so ingestion and the agent read the
                                   same staging copy.
REHLA_ALLOW_PRODUCTION_CHROMA      Must be exactly ``1`` to allow a collection
                                   name without dev/staging/test in it.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Iterable

from rag.embeddings import get_embedder
from rag.vector_store import ChromaStore, stable_doc_id

logger = logging.getLogger(__name__)

DEFAULT_COLLECTION = "rehlaai_ingestion_dev"
DEFAULT_DIRECTORY = Path(__file__).resolve().parent.parent / "rag" / "ingestion_dev_chroma"


class ChromaSyncError(RuntimeError):
    """The isolated development index could not be updated."""


def _guard_collection_name(collection_name: str) -> None:
    lowered = collection_name.casefold()
    if any(token in lowered for token in ("dev", "staging", "test")):
        return
    if os.getenv("REHLA_ALLOW_PRODUCTION_CHROMA") == "1":
        logger.warning("Chroma production override enabled for collection %s", collection_name)
        return
    raise ChromaSyncError(
        "Refusing to sync into a non-development Chroma collection. "
        "Use a collection name containing dev/staging/test, or set "
        "REHLA_ALLOW_PRODUCTION_CHROMA=1 after explicit approval."
    )


def _record_value(record: Any, field: str) -> Any:
    if isinstance(record, dict):
        return record.get(field)
    return getattr(record, field, None)


def _category_text(record: Any) -> str:
    category = _record_value(record, "category") or {}
    if isinstance(category, dict):
        main = category.get("main") or ""
        subs = category.get("subcategories") or []
        return ", ".join([str(main), *[str(item) for item in subs]]).strip(", ")
    return str(category)


def place_documents(record: Any, *, batch_id: str, source_sha256: str) -> list[dict[str, Any]]:
    """Build stable, descriptive documents for one approved place."""
    external_id = str(_record_value(record, "external_id") or "")
    name = str(_record_value(record, "name") or "")
    city = str(_record_value(record, "city") or "")
    category = _category_text(record)
    place_id = str(_record_value(record, "id") or "")
    metadata = _record_value(record, "place_metadata") or {}
    verification = ""
    if isinstance(metadata, dict):
        verification = str((metadata.get("provenance") or {}).get("verification_status") or "")

    documents = []
    for language, name_value, description_value in (
        ("en", name, _record_value(record, "description")),
        ("ar", _record_value(record, "name_ar"), _record_value(record, "description_ar")),
    ):
        if not name_value and not description_value:
            continue
        body = "\n".join(
            part
            for part in (
                str(name_value or ""),
                f"City: {city}" if city else "",
                f"Category: {category}" if category else "",
                str(description_value or ""),
            )
            if part
        ).strip()
        if not body:
            continue
        documents.append(
            {
                "id": stable_doc_id("place", external_id, language),
                "text": body,
                "metadata": {
                    "collection": "places",
                    "section": "dataset_place",
                    "source_type": "dataset",
                    "source_file": "approved_ingestion",
                    "source_sha256": source_sha256,
                    "batch_id": batch_id,
                    "place_id": place_id,
                    "external_id": external_id,
                    "name": str(name_value or name),
                    "city": city,
                    "category": category,
                    "language": language,
                    "verification_status": verification,
                },
            }
        )
    return documents


class PlaceChromaSync:
    """Upserts approved places into an isolated development collection."""

    def __init__(self, store: ChromaStore | None = None, embedder: Any | None = None) -> None:
        # Prefer the dedicated ingestion overrides, then the shared retrieval
        # target. Falling back to REHLA_RAG_* keeps ingestion and the agent on
        # the same staging corpus; production defaults are unchanged.
        collection_name = (
            os.getenv("REHLA_INGESTION_CHROMA_COLLECTION")
            or os.getenv("REHLA_RAG_COLLECTION")
            or DEFAULT_COLLECTION
        )
        _guard_collection_name(collection_name)
        directory = (
            os.getenv("REHLA_INGESTION_CHROMA_DIR")
            or os.getenv("REHLA_RAG_CHROMA_DIR")
            or str(DEFAULT_DIRECTORY)
        )
        self.collection_name = collection_name
        self.store = store or ChromaStore(
            persist_directory=directory,
            collection_name=collection_name,
        )
        self.embedder = embedder

    def sync(
        self,
        records: Iterable[Any],
        *,
        batch_id: str,
        source_sha256: str,
    ) -> dict[str, Any]:
        records = list(records)
        documents: list[dict[str, Any]] = []
        for record in records:
            documents.extend(
                place_documents(record, batch_id=batch_id, source_sha256=source_sha256)
            )

        # Remove stale language variants for these places, then upsert the
        # current text. Stable IDs make retries idempotent.
        for record in records:
            external_id = str(_record_value(record, "external_id") or "")
            if external_id:
                try:
                    self.store.delete(where={"external_id": external_id})
                except Exception:
                    logger.debug("No prior Chroma rows to delete for %s", external_id)

        if not documents:
            return {"indexed": 0, "collection": self.collection_name}

        embedder = self.embedder or get_embedder()
        texts = [document["text"] for document in documents]
        embeddings = embedder.embed_documents(texts)
        indexed = self.store.upsert(
            doc_ids=[document["id"] for document in documents],
            documents=texts,
            metadatas=[document["metadata"] for document in documents],
            embeddings=embeddings,
        )
        return {
            "indexed": indexed,
            "collection": self.collection_name,
            "documents": len(documents),
        }
