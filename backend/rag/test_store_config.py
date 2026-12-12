"""RAG store configuration tests (no model, no Chroma connection)."""

from pathlib import Path

from rag.vector_store import CHROMA_COLLECTION_NAME, CHROMA_PERSIST_DIRECTORY, store_from_env


def test_store_defaults_to_production_corpus(monkeypatch) -> None:
    monkeypatch.delenv("REHLA_RAG_CHROMA_DIR", raising=False)
    monkeypatch.delenv("REHLA_RAG_COLLECTION", raising=False)

    store = store_from_env()

    assert store.persist_directory == Path(CHROMA_PERSIST_DIRECTORY)
    assert store.collection_name == CHROMA_COLLECTION_NAME


def test_store_honours_staging_overrides(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("REHLA_RAG_CHROMA_DIR", str(tmp_path))
    monkeypatch.setenv("REHLA_RAG_COLLECTION", "rehlai_knowledge_staging")

    store = store_from_env()

    assert store.persist_directory == tmp_path
    assert store.collection_name == "rehlai_knowledge_staging"
