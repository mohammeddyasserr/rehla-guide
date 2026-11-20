"""Convert extracted PDF content into chunks ready for embedding."""

import hashlib
import logging
import re
from typing import List

from langchain_text_splitters import RecursiveCharacterTextSplitter

from rag.ingestion.extractor import PDFContent

logger = logging.getLogger(__name__)


class KBDocument:
    """A chunk ready for embedding with its metadata."""

    __slots__ = ("doc_id", "content", "metadata")

    def __init__(self, doc_id: str, content: str, metadata: dict) -> None:
        self.doc_id = doc_id
        self.content = content
        self.metadata = metadata

    def as_dict(self) -> dict:
        return {
            "doc_id": self.doc_id,
            "content": self.content,
            "metadata": dict(self.metadata),
        }

    def __repr__(self) -> str:
        return f"KBDocument({self.doc_id!r}, {len(self.content)} chars)"


class KBChunker:
    """Convert extracted PDF content into retrievable chunks."""

    def __init__(
        self,
        chunk_size: int = 300,
        chunk_overlap: int = 45,
    ) -> None:
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", "! ", "? ", "; ", " ", ""],
            keep_separator=True,
        )

    def _clean_content(self, content: str) -> str:
        """Remove unwanted dynamic and trip-planning information."""

        excluded_patterns = [
            r"opening\s*hours?",
            r"ticket\s*prices?",
            r"entrance\s*fees?",
            r"working\s*hours?",
            r"مواعيد\s*العمل",
            r"ساعات\s*العمل",
            r"أسعار\s*التذاكر",
            r"سعر\s*التذكرة",
            r"رسوم\s*الدخول",
            r"itinerary",
            r"trip\s*planning",
            r"route\s*planning",
            r"day[- ]by[- ]day\s*plan",
            r"خط\s*سير\s*الرحلة",
            r"برنامج\s*الرحلة",
            r"تخطيط\s*الرحلة",
            r"جدول\s*الرحلة",
        ]

        lines = content.splitlines()
        cleaned_lines = []

        for line in lines:
            if any(
                re.search(pattern, line, re.IGNORECASE)
                for pattern in excluded_patterns
            ):
                continue

            if line.strip():
                cleaned_lines.append(line.strip())

        return "\n".join(cleaned_lines).strip()

    def _split_if_needed(self, content: str) -> List[str]:
        """Split long content into smaller chunks."""

        if not content:
            return []

        if len(content) <= self.chunk_size:
            return [content]

        return [
            chunk.strip()
            for chunk in self._splitter.split_text(content)
            if chunk.strip()
        ]

    def _detect_language(self, content: str) -> str:
        """Detect whether the chunk contains Arabic or English text."""

        if re.search(r"[\u0600-\u06FF]", content):
            return "ar"

        return "en"

    def _create_doc_id(
        self,
        source_file: str,
        page_number: int,
        content_type: str,
        table_index: int,
        chunk_index: int,
    ) -> str:
        """Generate a deterministic ID for each chunk."""

        identifier = (
            f"{source_file}|{page_number}|{content_type}|"
            f"{table_index}|{chunk_index}"
        )

        return hashlib.sha1(
            identifier.encode("utf-8")
        ).hexdigest()

    def chunk_pdf_content(
        self,
        extracted_content: List[PDFContent],
    ) -> List[KBDocument]:
        """Convert extracted content from one or more PDFs into chunks."""

        documents = []
        seen_ids = set()
        global_chunk_index = 0

        for item in extracted_content:
            cleaned_content = self._clean_content(item.content)

            if not cleaned_content:
                continue

            chunks = self._split_if_needed(cleaned_content)

            for chunk in chunks:
                table_index = item.table_index or 0

                doc_id = self._create_doc_id(
                    source_file=item.source_file,
                    page_number=item.page_number,
                    content_type=item.content_type,
                    table_index=table_index,
                    chunk_index=global_chunk_index,
                )

                if doc_id in seen_ids:
                    continue

                seen_ids.add(doc_id)

                metadata = {
                    "source_file": item.source_file,
                    "page_number": item.page_number,
                    "page_end": item.page_number,
                    "content_type": item.content_type,
                    "table_index": table_index,
                    "chunk_index": global_chunk_index,
                    "language": self._detect_language(chunk),
                }

                documents.append(
                    KBDocument(
                        doc_id=doc_id,
                        content=chunk.strip(),
                        metadata=metadata,
                    )
                )

                global_chunk_index += 1

        logger.info(
            "Created %d chunks from extracted PDF content.",
            len(documents),
        )

        return documents
