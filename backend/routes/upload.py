from pathlib import Path

from fastapi import APIRouter, File, Request, UploadFile

from rag.ingestion.indexer import KBIndexer
from rag.ingestion.loader import PDFFile, delete_pdf, upload_pdf

router = APIRouter()


@router.post("/upload_pdf")
async def upload_pdf_endpoint(request: Request, file: UploadFile = File(...)):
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
        indexer = KBIndexer(embedder=request.app.state.global_embedder)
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
