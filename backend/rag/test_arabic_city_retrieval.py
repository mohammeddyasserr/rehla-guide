"""Real-corpus Arabic city retrieval regression test.

This test loads the actual 1024-dimension E5 embedder and queries the local
restored Chroma collection, so it is gated behind an explicit environment flag
and does not slow the default suite or run in environments without the model::

    $env:REHLA_RUN_EMBEDDING_TESTS="1"
    python -m pytest rag/test_arabic_city_retrieval.py

It reproduces the defect measured before the query-expansion fix: the Arabic
query "إيه أشهر المعالم السياحية في الأقصر؟" returned no Luxor document in its
top-7, because the Arabic city chunk never names the city.
"""

from __future__ import annotations

import os

import pytest

from rag.vector_store import ChromaStore

_RUN = os.getenv("REHLA_RUN_EMBEDDING_TESTS", "").strip() in {"1", "true", "yes"}
_HAS_STORE = ChromaStore().count() > 0

_requires_real_corpus = pytest.mark.skipif(
    not (_RUN and _HAS_STORE),
    reason="set REHLA_RUN_EMBEDDING_TESTS=1 with a populated backend/rag corpus",
)


def _top_doc_ids(query: str) -> tuple[str, list[str], list[str]]:
    # Imported lazily so the default suite never loads the embedding model.
    from agent.tools.rag_tool import rag_tool
    from rag.embeddings import get_embedder

    result = rag_tool(query=query, embedder=get_embedder(), top_k=7)
    return (
        result.get("expanded_query"),
        [document["doc_id"] for document in result["results"]],
        result.get("methods_used") or [],
    )


@_requires_real_corpus
def test_arabic_luxor_query_returns_luxor_knowledge():
    expanded, doc_ids, methods = _top_doc_ids("إيه أشهر المعالم السياحية في الأقصر؟")
    assert expanded and expanded.rstrip().endswith("Luxor")
    assert methods, "dense and sparse retrieval must both contribute"
    assert any(doc_id.startswith(("city_luxor", "luxor_temple_001", "karnak_001")) for doc_id in doc_ids)


@_requires_real_corpus
def test_arabic_aswan_query_returns_aswan_knowledge():
    expanded, doc_ids, _ = _top_doc_ids("إيه أفضل الأماكن السياحية في أسوان؟")
    assert expanded and expanded.rstrip().endswith("Aswan")
    assert any(
        doc_id.startswith(("city_aswan", "high_dam_001", "philae_001", "abu_simbel_001"))
        for doc_id in doc_ids
    )


@_requires_real_corpus
def test_arabic_cairo_query_returns_cairo_knowledge():
    expanded, doc_ids, _ = _top_doc_ids("أشهر الأماكن السياحية في القاهرة؟")
    assert expanded and expanded.rstrip().endswith("Cairo")
    assert any(
        doc_id.startswith(("city_cairo", "egyptian_museum_001", "khan_khalili_001", "citadel_001"))
        for doc_id in doc_ids
    )
