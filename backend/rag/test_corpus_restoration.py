"""Restoration and indexing regression tests.

These tests never touch the production Chroma collection, the configured
PostgreSQL database, or the immutable source dataset. The recovered corpus is
opened only from a temporary copy, and all writes go to pytest's tmp_path.

The source dataset lives outside the repository, so the data-dependent tests
skip (rather than fail) on a clean CI checkout where it has not been restored.
The Chroma round-trip tests run everywhere and guard the indexing contract.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

from importers.normalize import normalize_dataset  # noqa: E402
from rag.vector_store import ChromaStore  # noqa: E402

DATASET_PATH = Path(
    os.getenv("REHLA_SOURCE_DATASET")
    or r"D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json"
)
SOURCE_CHROMA_PATH = Path(
    os.getenv("REHLA_SOURCE_CHROMA")
    or r"D:\Egypt-AI-Tourism-Guide\data\chroma"
)

EXPECTED_SHA256 = "beeab78a0e976c70e7cf528d27c0f5b2d3b19511e86a390d0da6dd6815c4f753"
EXPECTED_PLACES = 28
EXPECTED_SOURCE_CHUNKS = 263

_requires_dataset = pytest.mark.skipif(
    not DATASET_PATH.is_file(), reason=f"recovered dataset not present at {DATASET_PATH}"
)
_requires_source_chroma = pytest.mark.skipif(
    not (SOURCE_CHROMA_PATH / "chroma.sqlite3").is_file(),
    reason=f"recovered Chroma store not present at {SOURCE_CHROMA_PATH}",
)


@_requires_dataset
def test_recovered_dataset_is_intact():
    """The original tourism dataset must keep its exact bytes and 28 places."""
    raw = DATASET_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == EXPECTED_SHA256

    data = json.loads(raw.decode("utf-8"))
    places = data["places"]
    assert len(places) == EXPECTED_PLACES

    place_ids = [place["place_id"] for place in places]
    assert len(set(place_ids)) == EXPECTED_PLACES
    for place in places:
        for field in ("id", "place_id", "name_en", "name_ar", "city", "category", "prices", "coordinates"):
            assert field in place, f"{place.get('place_id')} missing {field}"


@_requires_dataset
def test_recovered_dataset_normalizes_without_writes():
    """Normalization is pure and must accept every source record."""
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    result = normalize_dataset(
        data,
        source_file=str(DATASET_PATH),
        source_sha256=EXPECTED_SHA256,
        batch_id="restoration-test",
    )

    assert result.rejected == 0
    assert len(result.places) == EXPECTED_PLACES
    assert {place["external_id"] for place in result.places} == {
        place["place_id"] for place in data["places"]
    }


@_requires_source_chroma
def test_recovered_chroma_corpus_is_complete(tmp_path):
    """The recovered index must contain the full rehlai_knowledge corpus."""
    copy = tmp_path / "chroma"
    shutil.copytree(SOURCE_CHROMA_PATH, copy)

    store = ChromaStore(persist_directory=copy, collection_name="rehlai_knowledge")
    assert store.count() == EXPECTED_SOURCE_CHUNKS

    documents = store.get_all_documents()
    assert len(documents) == EXPECTED_SOURCE_CHUNKS
    assert all(document["content"] for document in documents)
    # Every chunk must retain provenance back to the source dataset.
    assert all(
        document["metadata"].get("source_file") == "rehlaai_rag_data_enhanced.json"
        for document in documents
    )


def _store(tmp_path: Path) -> ChromaStore:
    return ChromaStore(persist_directory=tmp_path / "chroma", collection_name="restoration_test")


def test_chroma_store_roundtrip_and_manifest(tmp_path):
    """Upsert, query, manifest persistence, and delete must all work."""
    store = _store(tmp_path)
    documents = ["Cairo pyramids guide", "Luxor temple guide"]
    embeddings = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)

    assert store.upsert(
        doc_ids=["doc-cairo", "doc-luxor"],
        documents=documents,
        metadatas=[
            {"collection": "place", "place_id": "giza_pyramids_001"},
            {"collection": "place", "place_id": "luxor_temple_001"},
        ],
        embeddings=embeddings,
    ) == 2
    assert store.count() == 2

    hits = store.query(np.array([1.0, 0.0, 0.0], dtype=np.float32), top_k=1)
    assert len(hits) == 1
    assert hits[0]["doc_id"] == "doc-cairo"
    assert hits[0]["metadata"]["place_id"] == "giza_pyramids_001"

    store.save_manifest({"doc-cairo": "sha1", "doc-luxor": "sha2"})
    assert store.load_manifest() == {"doc-cairo": "sha1", "doc-luxor": "sha2"}

    store.delete(ids=["doc-cairo"])
    assert store.count() == 1
    assert store.get_by_ids(["doc-luxor"])[0]["content"] == "Luxor temple guide"


def test_reingest_is_idempotent(tmp_path):
    """Stable IDs plus upsert must not duplicate documents on retry."""
    store = _store(tmp_path)
    embeddings = np.array([[1.0, 0.0, 0.0]], dtype=np.float32)
    kwargs = dict(
        doc_ids=["stable-id"],
        documents=["same content"],
        metadatas=[{"collection": "place"}],
        embeddings=embeddings,
    )

    store.upsert(**kwargs)
    store.upsert(**kwargs)

    assert store.count() == 1
    assert len(store.get_all_documents()) == 1
