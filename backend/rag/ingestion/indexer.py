
"""PDF indexing orchestrator: PDF -> chunks -> embeddings -> ChromaDB + BM25."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

from rag.embeddings import LocalEmbedder, get_embedder
from rag.ingestion.chunker import KBChunker
from rag.ingestion.extractor import extract_pdf_content
from rag.ingestion.loader import PDFFile
from rag.retrieval.sparse import SparseIndex
from rag.vector_store import ChromaStore


logger = logging.getLogger(__name__)


@dataclass
class IngestStats:
    total_docs: int = 0
    embedded_docs: int = 0
    skipped_unchanged: int = 0
    chroma_docs: int = 0
    elapsed_s: float = 0.0


class KBIndexer:
    """Builds and maintains indexes for PDF documents."""

    def __init__(
        self,
        embedder: Optional[LocalEmbedder] = None,
    ) -> None:
        self.embedder = embedder
        self.store = ChromaStore()
        self.chunker = KBChunker()
        self.sparse_index = SparseIndex(self.store)

    # ------------------------------------------------------------------
    def build(self, pdf_file: PDFFile) -> IngestStats:
        """Extract, chunk, embed, and index one PDF file."""

        started = time.time()

        stats = IngestStats()

        # 1. Extract PDF content.
        extracted_content = extract_pdf_content(pdf_file)

        # 2. Convert extracted content into chunks.
        documents = self.chunker.chunk_pdf_content(extracted_content)

        stats.total_docs = len(documents)

        if not documents:
            logger.warning("No content extracted from PDF: %s", pdf_file.name)
            stats.chroma_docs = self.store.count()
            stats.elapsed_s = time.time() - started
            return stats

        # 3. Load embedding model if not provided.
        if self.embedder is None:
            self.embedder = get_embedder()

        # 4. Generate embeddings.
        texts = [doc.content for doc in documents]

        logger.info(
            "Embedding %d chunks from %s",
            len(texts),
            pdf_file.name,
        )

        vectors = self.embedder.embed_documents(texts)

        # 5. Store documents in ChromaDB.
        self.store.upsert(
            doc_ids=[doc.doc_id for doc in documents],
            documents=texts,
            metadatas=[doc.metadata for doc in documents],
            embeddings=vectors,
        )

        stats.embedded_docs = len(documents)

        # 6. Refresh BM25 index.
        self.sparse_index.refresh()

        stats.chroma_docs = self.store.count()
        stats.elapsed_s = time.time() - started

        logger.info(
            "Indexing completed: %s | %d chunks | %.1fs",
            pdf_file.name,
            stats.embedded_docs,
            stats.elapsed_s,
        )

        return stats

    def delete_source(self, source_file: str) -> None:
        """Remove all indexed chunks belonging to one PDF source."""
        self.store.delete(where={"source_file": source_file})
        self.sparse_index.refresh()

    # ------------------------------------------------------------------
    def load_sparse_index(self) -> SparseIndex:
        """Return the current sparse index."""

        return self.sparse_index
