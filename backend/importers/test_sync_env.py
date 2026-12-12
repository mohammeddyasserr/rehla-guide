"""Ingestion and retrieval must be able to share one staging Chroma corpus.

These tests only construct the synchronizer; they never open Chroma or embed
anything, so the restored corpus and the staging copy are untouched.
"""

from pathlib import Path

import pytest

from importers.sync import ChromaSyncError, PlaceChromaSync


def _clear(monkeypatch) -> None:
    for name in (
        "REHLA_INGESTION_CHROMA_DIR",
        "REHLA_INGESTION_CHROMA_COLLECTION",
        "REHLA_RAG_CHROMA_DIR",
        "REHLA_RAG_COLLECTION",
        "REHLA_ALLOW_PRODUCTION_CHROMA",
    ):
        monkeypatch.delenv(name, raising=False)


def test_ingestion_uses_shared_rag_target_when_no_override(monkeypatch, tmp_path) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("REHLA_RAG_CHROMA_DIR", str(tmp_path))
    monkeypatch.setenv("REHLA_RAG_COLLECTION", "rehlai_knowledge_staging")

    sync = PlaceChromaSync()

    assert sync.collection_name == "rehlai_knowledge_staging"
    assert sync.store.persist_directory == tmp_path
    assert sync.store.collection_name == "rehlai_knowledge_staging"


def test_ingestion_specific_override_wins(monkeypatch, tmp_path) -> None:
    _clear(monkeypatch)
    shared = tmp_path / "shared"
    dedicated = tmp_path / "dedicated"
    monkeypatch.setenv("REHLA_RAG_CHROMA_DIR", str(shared))
    monkeypatch.setenv("REHLA_RAG_COLLECTION", "rehlai_knowledge_staging")
    monkeypatch.setenv("REHLA_INGESTION_CHROMA_DIR", str(dedicated))
    monkeypatch.setenv("REHLA_INGESTION_CHROMA_COLLECTION", "rehlaai_ingestion_dev")

    sync = PlaceChromaSync()

    assert sync.collection_name == "rehlaai_ingestion_dev"
    assert sync.store.persist_directory == dedicated


def test_original_collection_is_refused_without_explicit_override(monkeypatch) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("REHLA_RAG_COLLECTION", "rehlai_knowledge")

    with pytest.raises(ChromaSyncError):
        PlaceChromaSync()
