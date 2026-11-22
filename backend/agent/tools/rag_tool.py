from typing import Any, Dict, List, Optional

from rag.retrieval.hybrid import HybridRetriever
from rag.retrieval.dense import DenseRetriever
from rag.retrieval.sparse import SparseIndex
from rag.embeddings import LocalEmbedder, get_embedder
from rag.vector_store import ChromaStore


def rag_tool(
    dense_weight: float = 1,
    sparse_weight: float = 0,
    top_k: int = 7,
    dense_top_k: int = 8,
    sparse_top_k: int = 8,
    min_relevance_threshold: float = 0.0,
    query: str = "mohammed",
    embedder: Optional[LocalEmbedder] = None,
) -> Dict[str, Any]:

    # Initialize shared components
    store = ChromaStore()
    embedder = embedder or get_embedder()

    # Initialize Dense and Sparse retrievers
    dense = DenseRetriever(
        store=store,
        embedder=embedder,
        min_relevance_threshold=min_relevance_threshold,
    )

    sparse = SparseIndex(
        store=store,
    )

    # Initialize Hybrid retriever
    retriever = HybridRetriever(
        dense=dense,
        sparse=sparse,
        dense_weight=dense_weight,
        sparse_weight=sparse_weight,
        min_relevance_threshold=min_relevance_threshold,
        embedder=embedder,
        top_k=top_k,
        dense_top_k=dense_top_k,
        sparse_top_k=sparse_top_k,
    )

    # Retrieve documents and return only their text content plus the query
    result = retriever.retrieve(query)
    return {
        "query": result.query,
        "documents": [document.content for document in result.documents],
    }


if __name__ == "__main__":

    result = rag_tool(
        dense_weight=2,
        sparse_weight=2,
        min_relevance_threshold=0.0,
        query="mohammed",
    )

    print(result)
