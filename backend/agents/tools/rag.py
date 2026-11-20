from rag.retrieval.hybrid import HybridRetriever
from rag.schemas import RetrievalResult
from rag.embeddings import LocalEmbedder
from typing import  Optional

def rag_tool(dense_weight=2,sparse_weight=2,min_relevance_threshold=2,query="mohammed",embedder:Optional[LocalEmbedder] = None  ) -> RetrievalResult :
    retriever=HybridRetriever(dense_weight,sparse_weight,min_relevance_threshold,embedder)
    retrieved_docs=retriever.retrieve(query)
    return retrieved_docs