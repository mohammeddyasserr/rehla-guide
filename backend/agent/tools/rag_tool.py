import logging
from typing import Any, Dict, List, Optional

from rag.diagnostics import log_debug
from rag.relevance import select_documents
from rag.retrieval.hybrid import HybridRetriever
from rag.retrieval.dense import DenseRetriever
from rag.retrieval.sparse import SparseIndex
from rag.embeddings import LocalEmbedder, get_embedder
from rag.query_expansion import expand_query
from rag.vector_store import store_from_env

logger = logging.getLogger(__name__)


def rag_tool(
    dense_weight: float = 1,
    sparse_weight: float = 1,
    top_k: int = 7,
    dense_top_k: int = 8,
    sparse_top_k: int = 8,
    min_relevance_threshold: float = 0.0,
    query: str = "mohammed",
    embedder: Optional[LocalEmbedder] = None,
) -> Dict[str, Any]:

    # Initialize shared components. The store is environment-configurable so a
    # staging deployment can read a copy of the corpus (REHLA_RAG_CHROMA_DIR /
    # REHLA_RAG_COLLECTION) without touching the original restored collection.
    store = store_from_env()
    embedder = embedder or get_embedder()

    log_debug(
        logger,
        "store persist_dir=%s collection=%s count=%s",
        store.persist_directory.resolve(),
        store.collection_name,
        store.count(),
    )
    log_debug(
        logger,
        "embedder model=%s",
        getattr(embedder, "model_name", type(embedder).__name__),
    )
    try:
        log_debug(logger, "embedder dimension=%s", embedder.dimension)
    except Exception as exc:  # diagnostics must never break retrieval
        log_debug(logger, "embedder dimension unavailable: %s", type(exc).__name__)

    # Initialize Dense and Sparse retrievers
    dense = DenseRetriever(
        store=store,
        embedder=embedder,
        min_relevance_threshold=min_relevance_threshold,
    )

    sparse = SparseIndex(
        store=store,
    )

    # Retrieve a wider candidate pool, then keep the documents that are on the
    # requested city and answer the requested topic. RRF alone let generic
    # "Things to do" chunks outrank the city the user asked about.
    candidate_k = min(60, max(30, int(top_k) * 3))

    # Initialize Hybrid retriever
    retriever = HybridRetriever(
        dense=dense,
        sparse=sparse,
        dense_weight=dense_weight,
        sparse_weight=sparse_weight,
        min_relevance_threshold=min_relevance_threshold,
        embedder=embedder,
        top_k=candidate_k,
        dense_top_k=max(int(dense_top_k), candidate_k),
        sparse_top_k=max(int(sparse_top_k), candidate_k),
    )

    # Arabic city questions can miss their city's chunks because the Arabic
    # city overview does not always name the city. Append the canonical
    # English city name for retrieval only; the caller keeps its own query.
    retrieval_query = expand_query(query)
    log_debug(
        logger,
        "retrieval query original=%r expanded=%r",
        query,
        retrieval_query,
    )

    # Retrieve documents and return the content plus provenance/citations so
    # the LLM (and the API) can show where a claim came from. `documents` is
    # kept as plain text for backward compatibility.
    result = retriever.retrieve(retrieval_query)
    selected = select_documents(result.documents, query, top_k)

    log_debug(
        logger,
        "query=%r methods=%s retrieved=%d selected=%d",
        retrieval_query,
        result.methods_used,
        len(result.documents),
        len(selected),
    )
    for document in selected:
        log_debug(
            logger,
            "hit doc_id=%s score=%s distance=%s collection=%s section=%s "
            "source_type=%s source=%s content_chars=%d",
            document.doc_id,
            document.score,
            document.distance,
            document.collection,
            document.section,
            getattr(document.source_type, "value", document.source_type),
            document.source.model_dump(exclude_none=True),
            len(document.content or ""),
        )

    results = []
    for document in selected:
        source_type = getattr(document.source_type, "value", document.source_type)
        results.append({
            "doc_id": document.doc_id,
            "content": document.content,
            "score": document.score,
            "collection": document.collection,
            "section": document.section,
            "source_type": source_type,
            "source": document.source.model_dump(exclude_none=True),
            "metadata": document.metadata,
        })
    return {
        # Keep the caller's query in citations; expose the expansion only for
        # diagnostics so the user never sees an injected English city name.
        "query": query,
        "expanded_query": retrieval_query if retrieval_query != query else None,
        "documents": [document.content for document in selected],
        "results": results,
        "methods_used": result.methods_used,
    }


if __name__ == "__main__":

    result = rag_tool(
        dense_weight=2,
        sparse_weight=2,
        min_relevance_threshold=0.0,
        query="mohammed",
    )

    print(result)
