"""Load PDF documents from Supabase Storage."""

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

logger = logging.getLogger(__name__)


class KBLoadError(Exception):
    """Raised when loading PDF documents fails."""


@dataclass
class PDFFile:
    """Represents a PDF file downloaded from Supabase Storage."""

    name: str
    path: str
    content: bytes
    object_id: Optional[str] = None
    download_url: Optional[str] = None


def _get_storage_config():
    """Read Supabase Storage configuration from environment variables."""

    load_dotenv()

    docs_url = os.getenv("DOCS")
    database_url = os.getenv("DATABASE_URL")

    if not docs_url:
        raise KBLoadError("DOCS is missing from environment variables.")

    if not database_url:
        raise KBLoadError("DATABASE_URL is missing from environment variables.")

    parsed = urlparse(docs_url.rstrip("/"))
    parts = parsed.path.strip("/").split("/")

    try:
        public_index = parts.index("public")
        bucket_name = parts[public_index + 1]
    except (ValueError, IndexError):
        raise KBLoadError(
            "Invalid DOCS URL. Expected a public Supabase Storage bucket URL."
        )

    return docs_url.rstrip("/"), database_url, bucket_name


def _get_upload_storage_config():
    """Read Supabase upload configuration from environment variables."""

    load_dotenv()

    docs_url = os.getenv("DOCS")
    if not docs_url:
        raise KBLoadError("DOCS is missing from environment variables.")

    parsed = urlparse(docs_url.rstrip("/"))
    parts = parsed.path.strip("/").split("/")

    try:
        public_index = parts.index("public")
        bucket_name = parts[public_index + 1]
    except (ValueError, IndexError):
        raise KBLoadError("Invalid DOCS URL.")

    supabase_url = os.getenv("SUPABASE_URL") or f"{parsed.scheme}://{parsed.netloc}"

    api_key = next(
        (
            os.getenv(name)
            for name in (
                "SUPABASE_SERVICE_ROLE_KEY",
                "SUPABASE_KEY",
                "SUPABASE_ANON_KEY",
                "SERVICE_ROLE_KEY",
                "ANON_KEY",
                "VITE_SUPABASE_ANON_KEY",
            )
            if os.getenv(name)
        ),
        None,
    )

    if not api_key:
        raise KBLoadError(
            "A Supabase service-role or anon key is missing from environment variables."
        )

    return docs_url.rstrip("/"), supabase_url.rstrip("/"), bucket_name, api_key


def list_pdf_files() -> List[Dict[str, Any]]:
    """Discover all PDF files in the Supabase Storage bucket."""

    _, database_url, bucket_name = _get_storage_config()

    engine = create_engine(database_url, pool_pre_ping=True)

    query = text("""
        SELECT id, name
        FROM storage.objects
        WHERE bucket_id = :bucket_name
          AND LOWER(name) LIKE '%.pdf'
        ORDER BY name
    """)

    try:
        with engine.connect() as connection:
            rows = connection.execute(
                query,
                {"bucket_name": bucket_name},
            ).mappings().all()

        files = [dict(row) for row in rows]

        logger.info(
            "Found %d PDF files in bucket '%s'.",
            len(files),
            bucket_name,
        )

        return files

    except Exception as exc:
        raise KBLoadError(
            "Could not list PDF files from Supabase Storage. "
            "Check database access to storage.objects."
        ) from exc

    finally:
        engine.dispose()


def download_pdf(file_path: str) -> PDFFile:
    """Download a PDF into memory without saving it locally."""

    docs_url, _, _ = _get_storage_config()

    if not file_path.lower().endswith(".pdf"):
        raise KBLoadError(f"Not a PDF file: {file_path}")

    encoded_path = quote(file_path, safe="/")
    download_url = f"{docs_url}/{encoded_path}"

    request = Request(
        download_url,
        headers={"User-Agent": "RehlaGuide-RAG/1.0"},
    )

    try:
        with urlopen(request, timeout=60) as response:
            content = response.read()

        if not content.startswith(b"%PDF"):
            raise KBLoadError(f"Invalid PDF content: {file_path}")

        return PDFFile(
            name=file_path.split("/")[-1],
            path=file_path,
            content=content,
            download_url=download_url,
        )

    except KBLoadError:
        raise

    except Exception as exc:
        raise KBLoadError(
            f"Could not download PDF: {file_path}"
        ) from exc


def _storage_request(method: str, url: str, api_key: str, content: bytes = None, headers: dict = None):
    request_headers = {
        "Authorization": f"Bearer {api_key}",
        "apikey": api_key,
    }
    if headers:
        request_headers.update(headers)

    request = Request(url, data=content, headers=request_headers, method=method)

    try:
        with urlopen(request, timeout=60) as response:
            return response.read()
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        if exc.code == 403 or "row-level security policy" in detail.lower() or "unauthorized" in detail.lower():
            raise KBLoadError(
                "Supabase Storage rejected the upload or delete because of row-level security. "
                "Configure SUPABASE_SERVICE_ROLE_KEY for backend storage operations, or add a matching "
                "INSERT/DELETE RLS policy for the 'docs' bucket."
            ) from exc
        raise KBLoadError(
            f"Supabase Storage request failed ({exc.code}): {detail}"
        ) from exc
    except URLError as exc:
        raise KBLoadError(f"Could not reach Supabase Storage: {exc.reason}") from exc


def upload_pdf(filename: str, content: bytes) -> str:
    """Upload a PDF to the DOCS bucket and return its encoded object name."""

    if not filename.lower().endswith(".pdf"):
        raise KBLoadError("Only PDF files are allowed.")

    if not content.startswith(b"%PDF"):
        raise KBLoadError("Invalid PDF file.")

    _, supabase_url, bucket_name, api_key = _get_upload_storage_config()
    encoded_name = quote(filename, safe="/")
    upload_url = f"{supabase_url}/storage/v1/object/{bucket_name}/{encoded_name}"

    _storage_request(
        "POST",
        upload_url,
        api_key,
        content,
        {
            "Content-Type": "application/pdf",
            "x-upsert": "false",
        },
    )

    return encoded_name


def delete_pdf(encoded_name: str):
    """Delete a PDF object from the DOCS bucket."""

    _, supabase_url, bucket_name, api_key = _get_upload_storage_config()
    delete_url = f"{supabase_url}/storage/v1/object/{bucket_name}/{encoded_name}"
    _storage_request("DELETE", delete_url, api_key)


def load_pdfs_from_supabase() -> List[PDFFile]:
    """Discover and download all PDFs from Supabase Storage."""

    file_records = list_pdf_files()
    pdf_files = []

    for record in file_records:
        pdf = download_pdf(record["name"])
        pdf.object_id = str(record["id"])

        pdf_files.append(pdf)

        logger.info("Downloaded PDF: %s", pdf.name)

    logger.info("Successfully loaded %d PDF files.", len(pdf_files))

    return pdf_files
