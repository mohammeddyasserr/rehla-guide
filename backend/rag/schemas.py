"""Pydantic schemas shared across the RehlaAI RAG pipeline."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class VerificationStatus(str, Enum):
    """How trustworthy a fact in the knowledge base is."""

    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"
    MISSING = "missing"


class SourceType(str, Enum):
    """Where a piece of evidence came from."""

    KNOWLEDGE_BASE = "knowledge_base"
    DENSE = "dense_retrieval"
    SPARSE = "sparse_retrieval"
    STRUCTURED = "structured_retrieval"
    HYBRID = "hybrid_retrieval"


class SourceMetadata(BaseModel):
    source_file: Optional[str] = None
    page_number: Optional[int] = None
    page_end: Optional[int] = None
    content_type: Optional[str] = None
    table_index: Optional[int] = None
    chunk_index: Optional[int] = None
    language: Optional[str] = None


class VerificationMetadata(BaseModel):
    status: VerificationStatus = VerificationStatus.UNVERIFIED
    last_verified: Optional[str] = None
    notes: Optional[str] = None


class RetrievedDocument(BaseModel):
    """A single retrieved chunk or structured record."""

    doc_id: str
    content: str
    place_id: Optional[str] = None
    collection: str = "document"
    section: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    score: Optional[float] = None
    distance: Optional[float] = None
    rank: Optional[int] = None
    source_type: SourceType = SourceType.KNOWLEDGE_BASE
    verification: VerificationMetadata = Field(default_factory=VerificationMetadata)
    source: SourceMetadata = Field(default_factory=SourceMetadata)


class RetrievalResult(BaseModel):
    """Output of the retrieval layer (documents only)."""

    query: str
    documents: List[RetrievedDocument] = Field(default_factory=list)
    methods_used: List[str] = Field(default_factory=list)