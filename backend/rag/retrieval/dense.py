"""Dense (semantic) retrieval over the local ChromaDB collection."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np

from rag.diagnostics import log_debug
from rag.schemas import RetrievedDocument, SourceMetadata, SourceType
from rag.vector_store import ChromaStore
from rag.embeddings import LocalEmbedder

logger = logging.getLogger(__name__)

class DenseRetriever:
    """Semantic search using locally generated query embeddings."""

    def __init__(
        self,
        store: ChromaStore,
        embedder: LocalEmbedder,
        top_k: int = 8,
        min_relevance_threshold: float = 0.0,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.top_k = top_k
        self.min_relevance_threshold = min_relevance_threshold

    def retrieve(
        self,
        query: str,
        top_k: Optional[int] = None,
    ) -> List[RetrievedDocument]:
        """Embed the query locally and search ChromaDB.
        """
        result_top_k = self.top_k if top_k is None else top_k

        if not query or not query.strip():
            return []
        try:
            embedding = self.embedder.embed_query(query)
        except Exception:
            logger.exception("Query embedding failed in dense retriever")
            return []

        try:
            hits = self.store.query(
                query_embedding=embedding,
                top_k=result_top_k,
            )
        except Exception:
            logger.exception("Chroma query failed")
            return []

        log_debug(
            logger,
            "dense query=%r candidates=%d threshold=%s",
            query,
            len(hits),
            self.min_relevance_threshold,
        )

        documents: List[RetrievedDocument] = []
        rejected = 0
        for rank, hit in enumerate(hits, start=1):
            meta = hit.get("metadata") or {}
            similarity = hit.get("similarity")
            if similarity is not None and (
                np.isnan(similarity) or similarity < self.min_relevance_threshold
            ):
                rejected += 1
                log_debug(
                    logger,
                    "dense rejected doc_id=%s similarity=%s threshold=%s",
                    hit.get("doc_id"),
                    similarity,
                    self.min_relevance_threshold,
                )
                continue
            documents.append(
                RetrievedDocument(
                    doc_id=hit["doc_id"],
                    content=hit.get("content", ""),
                    collection=str(meta.get("collection", "document")),
                    section=meta.get("section"),
                    score=similarity,
                    distance=hit.get("distance"),
                    rank=rank,
                    source_type=SourceType.DENSE,
                    source=SourceMetadata(
                        source_file=meta.get("source_file"),
                        page_number=meta.get("page_number"),
                        page_end=meta.get("page_end"),
                        content_type=meta.get("content_type"),
                        table_index=meta.get("table_index"),
                        chunk_index=meta.get("chunk_index"),
                        language=meta.get("language"),
                    ),
                    metadata=dict(meta),
                )
            )
        log_debug(
            logger,
            "dense kept=%d rejected=%d",
            len(documents),
            rejected,
        )
        return documents