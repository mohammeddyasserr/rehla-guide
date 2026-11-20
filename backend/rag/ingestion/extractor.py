
"""Extract text and tables from PDF documents."""

import io
import logging
import re
from dataclasses import dataclass
from typing import List, Optional

import pymupdf
import pdfplumber

from rag.ingestion.loader import PDFFile

logger = logging.getLogger(__name__)


@dataclass
class PDFContent:
    """Represents extracted content from a PDF page."""

    source_file: str
    page_number: int
    content_type: str
    content: str
    table_index: Optional[int] = None


def _clean_text(text: str) -> str:
    """Clean extracted text without removing meaningful line breaks."""

    if not text:
        return ""

    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


def _format_table(table: List[List[Optional[str]]]) -> str:
    """Convert an extracted table into readable text."""

    if not table:
        return ""

    rows = [
        [
            _clean_text(str(cell)) if cell is not None else ""
            for cell in row
        ]
        for row in table
    ]

    rows = [row for row in rows if any(row)]

    if len(rows) < 2:
        return ""

    headers = rows[0]

    headers = [
        header if header else f"Column {index + 1}"
        for index, header in enumerate(headers)
    ]

    formatted_rows = []

    for row in rows[1:]:

        row = row[:len(headers)]
        row += [""] * (len(headers) - len(row))

        values = [
            f"{header}: {value}"
            for header, value in zip(headers, row)
            if value
        ]

        if values:
            formatted_rows.append("\n".join(values))

    return "\n\n".join(formatted_rows)


def extract_pdf_content(pdf_file: PDFFile) -> List[PDFContent]:
    """Extract page text and tables from one PDF file."""

    extracted_content = []

    try:
        with pymupdf.open(
            stream=pdf_file.content,
            filetype="pdf",
        ) as document:

            with pdfplumber.open(
                io.BytesIO(pdf_file.content)
            ) as pdf_tables:

                for page_index, page in enumerate(document):

                    page_number = page_index + 1

                    # Extract regular text.
                    text_content = _clean_text(
                        page.get_text("text")
                    )

                    if text_content:
                        extracted_content.append(
                            PDFContent(
                                source_file=pdf_file.name,
                                page_number=page_number,
                                content_type="text",
                                content=text_content,
                            )
                        )

                    # Extract tables from the corresponding page.
                    if page_index >= len(pdf_tables.pages):
                        logger.warning(
                            "Table page not found for %s, page %d",
                            pdf_file.name,
                            page_number,
                        )
                        continue

                    try:
                        tables = pdf_tables.pages[
                            page_index
                        ].extract_tables()

                        for table_index, table in enumerate(
                            tables,
                            start=1,
                        ):

                            table_content = _format_table(table)

                            if table_content:
                                extracted_content.append(
                                    PDFContent(
                                        source_file=pdf_file.name,
                                        page_number=page_number,
                                        content_type="table",
                                        content=table_content,
                                        table_index=table_index,
                                    )
                                )

                    except Exception as exc:
                        logger.warning(
                            "Could not extract tables from %s, page %d: %s",
                            pdf_file.name,
                            page_number,
                            exc,
                        )

        logger.info(
            "Extracted %d content items from %s",
            len(extracted_content),
            pdf_file.name,
        )

        return extracted_content

    except Exception as exc:
        raise RuntimeError(
            f"Failed to extract content from PDF: {pdf_file.name}"
        ) from exc


def extract_pdfs_content(
    pdf_files: List[PDFFile],
) -> List[PDFContent]:
    """Extract text and tables from multiple PDF files."""

    all_content = []

    for pdf_file in pdf_files:
        content = extract_pdf_content(pdf_file)
        all_content.extend(content)

    logger.info(
        "Extracted %d content items from %d PDF files.",
        len(all_content),
        len(pdf_files),
    )

    return all_content
