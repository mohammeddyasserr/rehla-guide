"""Dense (semantic) retrieval over the local ChromaDB collection."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np

from rag.schemas import RetrievedDocument, SourceMetadata, SourceType, VerificationMetadata, VerificationStatus
from rag.vector_store import ChromaStore
from rag.embeddings import LocalEmbedder

logger = logging.getLogger(__name__)

class DenseRetriever:
    """Semantic search using locally generated query embeddings."""

    def __init__(
        self,
        store: ChromaStore,
        embedder: Optional[LocalEmbedder] = None,
    ) -> None:
        self.store = store
        self.embedder = embedder

    @staticmethod
    def _status_from(value: Optional[str]) -> VerificationStatus:
        try:
            return VerificationStatus(value) if value else VerificationStatus.UNVERIFIED
        except ValueError:
            return VerificationStatus.UNVERIFIED

    def retrieve(
        self,
        query: str,
        top_k: int = 8,
    ) -> List[RetrievedDocument]:
        """Embed the query locally and search ChromaDB.
        """
        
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
                top_k=top_k,
            )
        except Exception:
            logger.exception("Chroma query failed")
            return []

        documents: List[RetrievedDocument] = []
        for rank, hit in enumerate(hits, start=1):
            meta = hit.get("metadata") or {}
            similarity = hit.get("similarity")
            if similarity is not None and (
                np.isnan(similarity) or similarity < self.config.min_relevance_threshold
            ):
                continue
            documents.append(
                RetrievedDocument(
                    doc_id=hit["doc_id"],
                    content=hit.get("content", ""),
                    place_id=meta.get("place_id"),
                    collection=str(meta.get("collection", "document")),
                    section=meta.get("section"),
                    metadata=dict(meta),
                    score=similarity,
                    distance=hit.get("distance"),
                    rank=rank,
                    source_type=SourceType.DENSE,
                    verification=VerificationMetadata(
                        status=self._status_from(meta.get("verification_status")),
                        last_verified=meta.get("last_verified"),
                        notes=meta.get("kb_disclaimer"),
                    ), #####da ehhhhhhhhhhhh
                    source=SourceMetadata(
                        source_file=meta.get("source_file"),
                        kb_version=meta.get("kb_version"),
                        kb_last_updated=meta.get("kb_last_updated"),
                    ), # da ehhhhhhhhhhhhhh
                )
            )
        return documents