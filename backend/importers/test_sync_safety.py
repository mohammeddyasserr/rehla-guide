"""Safety tests for ingestion Chroma sync (no Chroma store is opened)."""

from __future__ import annotations

import pytest

from importers.sync import ChromaSyncError, _guard_collection_name, place_documents


def test_production_collection_name_is_refused_without_override(monkeypatch):
    monkeypatch.delenv("REHLA_ALLOW_PRODUCTION_CHROMA", raising=False)

    with pytest.raises(ChromaSyncError, match="non-development"):
        _guard_collection_name("rehlai_knowledge")


def test_dev_staging_and_test_names_are_allowed(monkeypatch):
    monkeypatch.delenv("REHLA_ALLOW_PRODUCTION_CHROMA", raising=False)

    for name in ("rehlai_ingestion_dev", "rehlai_staging", "rehlai_test"):
        _guard_collection_name(name)


def test_explicit_production_override_is_required_and_exact(monkeypatch):
    for value in ("true", "yes", "0", ""):
        monkeypatch.setenv("REHLA_ALLOW_PRODUCTION_CHROMA", value)
        with pytest.raises(ChromaSyncError):
            _guard_collection_name("rehlai_knowledge")

    monkeypatch.setenv("REHLA_ALLOW_PRODUCTION_CHROMA", "1")
    _guard_collection_name("rehlai_knowledge")


def test_place_documents_have_stable_ids_per_language():
    record = {
        "id": "place-uuid",
        "external_id": "giza_pyramids_001",
        "name": "Giza Pyramids",
        "name_ar": "أهرامات الجيزة",
        "description": "Ancient pyramids.",
        "description_ar": "أهرامات قديمة.",
        "city": "Giza",
        "category": {"main": "historical", "subcategories": ["unesco"]},
    }

    first = place_documents(record, batch_id="b1", source_sha256="sha")
    second = place_documents(record, batch_id="b1", source_sha256="sha")

    assert [doc["id"] for doc in first] == [doc["id"] for doc in second]
    assert len({doc["id"] for doc in first}) == len(first) == 2
    assert {doc["metadata"]["language"] for doc in first} == {"en", "ar"}
    assert all(doc["metadata"]["external_id"] == "giza_pyramids_001" for doc in first)
