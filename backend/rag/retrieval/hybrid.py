"""Hybrid retrieval: dense + sparse fusion via Reciprocal Rank Fusion.

RRF formula: score(d) = sum over systems s of weight_s / (rrf_k + rank_s(d)),
where rank_s(d) is the 1-based rank of document d in the result list.
Only ranks are fused, avoiding incompatible raw score scales such BM25 and
cosine similarity.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from rag.query_processing import ProcessedQuery, QueryProcessor
from rag.retrieval.dense import DenseRetriever
from rag.retrieval.sparse import SparseIndex
from rag.schemas import RetrievalResult, RetrievedDocument, SourceType

logger = logging.getLogger(__name__)


class HybridRetriever:
    """Fuse dense and sparse retrieval using weighted Reciprocal Rank Fusion."""

    def __init__(
        self,
        dense: DenseRetriever,
        sparse: SparseIndex,
        query_processor: QueryProcessor,
        top_k: int = 4,
        dense_top_k: int = 8,
        sparse_top_k: int = 8,
        rrf_k: int = 60,
        dense_weight: float = 1.0,
        sparse_weight: float = 1.0,
        structured_weight: float = 1.5,
        min_relevance_threshold: float = 0.0,
    ) -> None:
        self.dense = dense
        self.sparse = sparse
        self.qp = query_processor
        self.top_k = top_k
        self.dense_top_k = dense_top_k
        self.sparse_top_k = sparse_top_k
        self.rrf_k = rrf_k
        self.dense_weight = dense_weight
        self.sparse_weight = sparse_weight
        self.structured_weight = structured_weight
        self.min_relevance_threshold = min_relevance_threshold

    def retrieve(
        self,
        query: str,
        filters: Optional[Dict[str, Any]] = None,
        top_k: Optional[int] = None,
        processed: Optional[ProcessedQuery] = None,
        dense_top_k: Optional[int] = None,
        sparse_top_k: Optional[int] = None,
        rrf_k: Optional[int] = None,
    ) -> RetrievalResult:
        result_top_k = self.top_k if top_k is None else top_k
        result_dense_top_k = (
            self.dense_top_k if dense_top_k is None else dense_top_k
        )
        result_sparse_top_k = (
            self.sparse_top_k if sparse_top_k is None else sparse_top_k
        )
        result_rrf_k = self.rrf_k if rrf_k is None else rrf_k
        pq = processed or self.qp.process(query)
        effective_filters = {**pq.filters, **(filters or {})}
        warnings: List[str] = list(pq.warnings)
        methods: List[str] = []

        dense_docs: List[RetrievedDocument] = []
        sparse_hits: List[Dict[str, Any]] = []

        if pq.normalized:
            dense_docs = self.dense.retrieve(
                query, top_k=result_dense_top_k
            )
            if dense_docs:
                methods.append("dense")

            sparse_hits = self.sparse.search(
                query, top_k=result_sparse_top_k
            )
            if sparse_hits:
                methods.append("sparse")

        fused = self._rrf_fuse(
            dense_docs=dense_docs,
            sparse_hits=sparse_hits,
            rrf_k=result_rrf_k,
        )

        if not fused:
            warnings.append("no_relevant_results")

        return RetrievalResult(
            query=query,
            documents=fused[:result_top_k],
            structured_records=[],
            structured_extras=[],
            intent=pq.intent,
            intents=list(pq.intents or ([pq.intent] if pq.intent else [])),
            detected_entities={
                "places": pq.detected_places,
                "city": pq.detected_city,
                "cities": pq.detected_cities,
                "structured_fields": pq.structured_fields,
                "days": pq.days,
            },
            filters=effective_filters,
            methods_used=sorted(set(methods)),
            warnings=warnings,
        )

    def _rrf_fuse(
        self,
        dense_docs: List[RetrievedDocument],
        sparse_hits: List[Dict[str, Any]],
        rrf_k: Optional[int] = None,
    ) -> List[RetrievedDocument]:
        """Fuse dense and sparse ranked lists with weighted RRF."""
        scores: Dict[str, float] = {}
        first_seen: Dict[str, RetrievedDocument] = {}
        k = self.rrf_k if rrf_k is None else rrf_k

        for rank, doc in enumerate(dense_docs, start=1):
            scores[doc.doc_id] = scores.get(doc.doc_id, 0.0) + (
                self.dense_weight / (k + rank)
            )
            first_seen.setdefault(doc.doc_id, doc)

        sparse_doc_ids = set()
        for rank, hit in enumerate(sparse_hits, start=1):
            doc_id = hit["doc_id"]
            sparse_doc_ids.add(doc_id)
            scores[doc_id] = scores.get(doc_id, 0.0) + (
                self.sparse_weight / (k + rank)
            )
            if doc_id not in first_seen:
                meta = hit.get("metadata", {})
                first_seen[doc_id] = RetrievedDocument(
                    doc_id=doc_id,
                    content=hit.get("content", ""),
                    place_id=meta.get("place_id"),
                    collection=str(meta.get("collection", "document")),
                    section=meta.get("section"),
                    metadata=dict(meta),
                    score=None,
                    rank=rank,
                    source_type=SourceType.SPARSE,
                )

        dense_doc_ids = {doc.doc_id for doc in dense_docs}
        ordered_ids = sorted(scores, key=lambda doc_id: scores[doc_id], reverse=True)

        fused: List[RetrievedDocument] = []
        for rank, doc_id in enumerate(ordered_ids, start=1):
            doc = first_seen[doc_id].model_copy(deep=True)
            doc.score = scores[doc_id]
            doc.rank = rank

            if doc_id in dense_doc_ids and doc_id in sparse_doc_ids:
                doc.source_type = SourceType.HYBRID

            fused.append(doc)

        return fused

    def deduplicate_by_content(
        self, docs: List[RetrievedDocument]
    ) -> List[RetrievedDocument]:
        """Remove duplicate content, keeping the highest-ranked document."""
        seen = set()
        output: List[RetrievedDocument] = []

        for doc in docs:
            key = doc.content.strip()
            if key in seen:
                continue
            seen.add(key)
            output.append(doc)

        return output
