"""Regression tests: disabled retrievers must not contribute or be reported.

A zero weight means the retriever is off. Before this fix the hybrid retriever
still ran sparse search and labelled overlapping docs ``HYBRID`` while the tool
defaulted to ``sparse_weight=0``, so responses claimed ``dense+sparse`` fusion
that never happened.
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from rag.retrieval.hybrid import HybridRetriever
from rag.schemas import RetrievedDocument, SourceType


class _FakeDense:
    def __init__(self, docs):
        self._docs = docs
        self.calls = 0

    def retrieve(self, query, top_k=None):
        self.calls += 1
        return list(self._docs)


class _FakeSparse:
    def __init__(self, hits):
        self._hits = hits
        self.calls = 0

    def search(self, query, top_k=None):
        self.calls += 1
        return list(self._hits)


def _doc(doc_id, content, score=0.9):
    return RetrievedDocument(
        doc_id=doc_id,
        content=content,
        score=score,
        source_type=SourceType.DENSE,
    )


def _hit(doc_id, content):
    return {
        "doc_id": doc_id,
        "content": content,
        "metadata": {"collection": "places"},
        "score": 1.0,
    }


def test_zero_sparse_weight_skips_sparse_and_reports_dense_only():
    dense = _FakeDense([_doc("d1", "Cairo"), _doc("d2", "Giza")])
    sparse = _FakeSparse([_hit("d1", "Cairo"), _hit("d3", "Luxor")])
    retriever = HybridRetriever(dense=dense, sparse=sparse, dense_weight=1, sparse_weight=0)

    result = retriever.retrieve("cairo")

    assert sparse.calls == 0
    assert result.methods_used == ["dense"]
    assert {doc.doc_id for doc in result.documents} == {"d1", "d2"}
    assert all(doc.source_type is SourceType.DENSE for doc in result.documents)


def test_zero_dense_weight_skips_dense_and_reports_sparse_only():
    dense = _FakeDense([_doc("d1", "Cairo")])
    sparse = _FakeSparse([_hit("d2", "Luxor")])
    retriever = HybridRetriever(dense=dense, sparse=sparse, dense_weight=0, sparse_weight=1)

    result = retriever.retrieve("luxor")

    assert dense.calls == 0
    assert result.methods_used == ["sparse"]
    assert [doc.doc_id for doc in result.documents] == ["d2"]


def test_both_methods_active_marks_overlap_as_hybrid():
    dense = _FakeDense([_doc("d1", "Cairo")])
    sparse = _FakeSparse([_hit("d1", "Cairo")])
    retriever = HybridRetriever(dense=dense, sparse=sparse, dense_weight=1, sparse_weight=1)

    result = retriever.retrieve("cairo")

    assert result.methods_used == ["dense", "sparse"]
    assert result.documents[0].doc_id == "d1"
    assert result.documents[0].source_type is SourceType.HYBRID


def test_both_weights_zero_returns_nothing():
    dense = _FakeDense([_doc("d1", "Cairo")])
    sparse = _FakeSparse([_hit("d1", "Cairo")])
    retriever = HybridRetriever(dense=dense, sparse=sparse, dense_weight=0, sparse_weight=0)

    result = retriever.retrieve("cairo")

    assert dense.calls == 0
    assert sparse.calls == 0
    assert result.documents == []
    assert result.methods_used == []
