"""Sparse (keyword) retrieval over chunks stored in ChromaDB."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from rank_bm25 import BM25Okapi

from rag.diagnostics import log_debug
from rag.retrieval.normalize import tokenize
from rag.vector_store import ChromaStore


logger = logging.getLogger(__name__)


def _index_text(doc: Dict[str, Any]) -> str:
    """Content plus the place names, so a name query finds every section.

    A practical chunk is structured JSON with English labels; the Arabic place
    name lives only in its metadata. Without the metadata, "كم سعر تذكرة
    الكرنك؟" could never retrieve the Karnak prices chunk.
    """
    metadata = doc.get("metadata") or {}
    names: List[str] = []
    if isinstance(metadata, dict):
        for key in ("place_name", "name_arabic", "title"):
            value = metadata.get(key)
            if value:
                names.append(str(value))
    names.append(str(doc.get("content") or ""))
    return " ".join(names)


class SparseIndex:
    """BM25 index over the KB corpus with Arabic-aware tokenization."""

    def __init__(self,
                  store: ChromaStore,
                top_k: int = 8,) -> None:
        self.store = store
        self._bm25: Optional[BM25Okapi] = None
        self._docs: List[Dict[str, Any]] = []
        self._tokenized: List[List[str]] = []
        self.top_k = top_k
        self.refresh()

    def rebuild(self, corpus: List[Dict[str, Any]]) -> None:
        """(Re)build the BM25 index from a list of corpus documents."""
        seen = set()
        docs: List[Dict[str, Any]] = []
        for doc in corpus:
            doc_id = doc.get("doc_id")
            if not doc_id or doc_id in seen or not doc.get("content"):
                continue
            seen.add(doc_id)
            docs.append(doc)
        self._docs = docs
        self._tokenized = [tokenize(_index_text(d)) for d in docs]
        if docs:
            self._bm25 = BM25Okapi(self._tokenized)
        else:
            self._bm25 = None
        logger.info("BM25 index built over %d documents", len(docs))

    def refresh(self) -> None:
        """Rebuild the BM25 index from the current ChromaDB contents."""
        self.rebuild(self.store.get_all_documents())
        log_debug(logger, "sparse corpus_docs=%d bm25=%s", len(self._docs), self._bm25 is not None)

    # ------------------------------------------------------------------
    def search(self, query: str, top_k:Optional[int] = None) -> List[Dict[str, Any]]:
        """Keyword search. Returns doc_id/content/metadata/score hits."""
        if self._bm25 is None or not query or not query.strip():
            return []
        tokens = tokenize(query)
        if not tokens:
            return []
        log_debug(
            logger,
            "sparse query=%r tokens=%d corpus_docs=%d",
            query,
            len(tokens),
            len(self._docs),
        )
        scores = self._bm25.get_scores(tokens)
        ranked = sorted(
            zip(range(len(self._docs)), scores), key=lambda pair: pair[1], reverse=True
        )
        hits: List[Dict[str, Any]] = []
        result_top_k = self.top_k if top_k is None else top_k
        for idx, score in ranked[: max(0, result_top_k)]:
            if score <= 0:
                break
            doc = self._docs[idx]
            hits.append(
                {
                    "doc_id": doc["doc_id"],
                    "content": doc.get("content", ""),
                    "metadata": doc.get("metadata", {}),
                    "score": float(score),
                }
            )
        log_debug(
            logger,
            "sparse hits=%d top_score=%s",
            len(hits),
            hits[0]["score"] if hits else None,
        )
        return hits

    # ------------------------------------------------------------------
    def __len__(self) -> int:
        return len(self._docs)

    def get_doc(self, doc_id: str) -> Optional[Dict[str, Any]]:
        for doc in self._docs:
            if doc["doc_id"] == doc_id:
                return doc
        return None