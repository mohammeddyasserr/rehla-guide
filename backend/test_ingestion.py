from rag.ingestion.loader import download_pdf
from rag.ingestion.extractor import extract_pdf_content
from rag.ingestion.chunker import KBChunker
from rag.embeddings import get_embedder
from rag.vector_store import ChromaStore
from rag.retrieval.sparse import SparseIndex


def test_pdf_ingestion(file_path):

    # 1. Download PDF from Supabase
    pdf_file = download_pdf(file_path)
    print(f"Downloaded: {pdf_file.name}")

    # 2. Extract content
    extracted_content = extract_pdf_content(pdf_file)
    assert extracted_content, "No content extracted."

    print(f"Extracted items: {len(extracted_content)}")

    # 3. Create chunks
    chunker = KBChunker()
    documents = chunker.chunk_pdf_content(extracted_content)
    assert documents, "No chunks created."

    print(f"Created chunks: {len(documents)}")

    # 4. Generate embeddings
    embedder = get_embedder()
    texts = [doc.content for doc in documents]
    vectors = embedder.embed_documents(texts)

    print(f"Generated embeddings: {len(vectors)}")

    # 5. Store in ChromaDB
    store = ChromaStore()

    store.upsert(
        doc_ids=[doc.doc_id for doc in documents],
        documents=texts,
        metadatas=[doc.metadata for doc in documents],
        embeddings=vectors,
    )

    print(f"ChromaDB documents: {store.count()}")

    # 6. Build BM25
    sparse_index = SparseIndex(store)

    print(f"BM25 documents: {len(sparse_index)}")

    print("\nALL TESTS PASSED!")


if __name__ == "__main__":
    path="VLSI LAB 3.pdf"
    test_pdf_ingestion(path)