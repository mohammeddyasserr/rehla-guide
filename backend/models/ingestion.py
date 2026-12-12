"""Continuous dataset-ingestion history and review models.

Preview, approval, and synchronization state live here so every upload has a
durable report. These tables do not change the `places` schema and do not
activate or overwrite any place by themselves.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


JsonType = JSON().with_variant(JSONB, "postgresql")


class IngestionBatch(Base):
    __tablename__ = "ingestion_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    source_name = Column(Text, nullable=False)
    source_format = Column(Text, nullable=False)
    source_sha256 = Column(Text, nullable=False)
    # One canonical batch per content hash; repeated uploads return this row.
    batch_key = Column(Text, nullable=False, unique=True)

    # previewed | pending_review | applied | rejected | failed
    status = Column(Text, nullable=False, default="previewed", server_default="previewed")
    # not_started | pending | in_sync | failed | partial
    sync_status = Column(Text, nullable=False, default="not_started", server_default="not_started")
    postgres_status = Column(Text, nullable=False, default="not_started", server_default="not_started")
    chroma_status = Column(Text, nullable=False, default="not_started", server_default="not_started")

    counts = Column(JsonType, nullable=False, default=dict)
    report = Column(JsonType, nullable=False, default=dict)

    created_by = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now())
    approved_by = Column(Text)
    approved_at = Column(DateTime(timezone=True))
    applied_at = Column(DateTime(timezone=True))
    sync_error = Column(Text)
    retry_count = Column(Integer, nullable=False, default=0, server_default="0")

    items = None  # relationship configured lazily in service queries

    __table_args__ = (
        Index("ix_ingestion_batches_sha256", "source_sha256"),
        Index("ix_ingestion_batches_status", "status"),
    )


class IngestionItem(Base):
    __tablename__ = "ingestion_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    batch_id = Column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_batches.id", ondelete="CASCADE"),
        nullable=False,
    )

    external_id = Column(Text, nullable=False)
    name = Column(Text)
    city = Column(Text)
    # create | update | unchanged | duplicate | conflict | rejected
    action = Column(Text, nullable=False)
    # pending | applied | skipped | failed
    status = Column(Text, nullable=False, default="pending", server_default="pending")
    existing_place_id = Column(Text)
    existing_external_id = Column(Text)

    source_record_sha256 = Column(Text)
    normalized = Column(JsonType, nullable=False, default=dict)
    changes = Column(JsonType, nullable=False, default=list)
    conflicts = Column(JsonType, nullable=False, default=list)
    warnings = Column(JsonType, nullable=False, default=list)
    decision = Column(JsonType, nullable=False, default=dict)
    error = Column(Text)
    manual_verified = Column(Boolean, nullable=False, default=False, server_default="false")

    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("batch_id", "external_id", name="ux_ingestion_items_batch_external"),
        Index("ix_ingestion_items_batch_status", "batch_id", "status"),
    )
