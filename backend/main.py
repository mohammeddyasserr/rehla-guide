from fastapi import Depends, FastAPI, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from config.settings import settings
from sqlalchemy.orm import Session
from sqlalchemy import text
from database import get_db
from services.api_keys_rotator import APIKeyResponse, APIKeysRotator
from rag.embeddings import LocalEmbedder
from agents.tools.rag_tool import rag_tool
from pathlib import Path

from rag.ingestion.indexer import KBIndexer
from rag.ingestion.loader import PDFFile, delete_pdf, upload_pdf

app = FastAPI(title=settings.app_name)

api_keys_rotator = APIKeysRotator()
global_embedder = LocalEmbedder()

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def health(db: Session = Depends(get_db)):
    result = db.execute(text("SELECT 1"))
    return {"database": result.scalar()}


@app.get("/test_api_keys", response_model=list[APIKeyResponse])
def get_api_keys():
    return api_keys_rotator.get_api()


@app.get("/test_retrieval")
def get_retrieval(query: str = "mohammed"):
    result = rag_tool(
        query=query,
        embedder=global_embedder,
    )
    return result.model_dump()


@app.post("/upload_pdf")
async def upload_pdf_endpoint(file: UploadFile = File(...)):
    if not file.filename:
        return {"status": "failed", "error": "No filename was provided"}

    filename = Path(file.filename).name
    if not filename.lower().endswith(".pdf"):
        return {"status": "failed", "error": "Only PDF files are allowed"}

    try:
        content = await file.read()
    except Exception as exc:
        return {"status": "failed", "error": f"Could not read uploaded file: {exc}"}

    if not content.startswith(b"%PDF"):
        return {"status": "failed", "error": "Invalid PDF file"}

    encoded_name = None

    try:
        encoded_name = upload_pdf(filename, content)

        pdf_file = PDFFile(name=filename, path=filename, content=content)
        indexer = KBIndexer(embedder=global_embedder)
        stats = indexer.build(pdf_file)

        if stats.total_docs == 0 or stats.embedded_docs == 0:
            cleanup_error = None
            try:
                delete_pdf(encoded_name)
            except Exception as exc:
                cleanup_error = str(exc)

            response = {
                "status": "failed",
                "error": "Chunking or indexing produced no documents",
                "filename": filename,
            }
            if cleanup_error:
                response["cleanup_error"] = cleanup_error
            return response

        return {
            "status": "success",
            "filename": filename,
            "total_chunks": stats.total_docs,
            "indexed_chunks": stats.embedded_docs,
        }

    except Exception as exc:
        cleanup_error = None
        if encoded_name:
            try:
                delete_pdf(encoded_name)
            except Exception as delete_exc:
                cleanup_error = str(delete_exc)

        response = {
            "status": "failed",
            "error": str(exc),
            "filename": filename,
        }
        if cleanup_error:
            response["cleanup_error"] = cleanup_error
        return response