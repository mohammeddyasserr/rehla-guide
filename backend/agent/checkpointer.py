"""Supabase PostgreSQL checkpointer for Rehla Guide's LangGraph."""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Iterator

logger = logging.getLogger(__name__)


def _get_database_url() -> str:
    """Get and validate the Supabase PostgreSQL connection string."""
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError(
            "DATABASE_URL is not configured. Add the PostgreSQL "
            "connection string from your Supabase project."
        )

    # Convert SQLAlchemy-style URL to psycopg-compatible URL.
    database_url = database_url.replace(
        "postgresql+psycopg2://", "postgresql://", 1
    ).replace(
        "postgresql+psycopg://", "postgresql://", 1
    )

    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError(
            "DATABASE_URL must be a PostgreSQL connection string."
        )

    return database_url


@contextmanager
def get_checkpointer() -> Iterator[object]:
    """Create, initialize, and yield the Supabase-backed checkpointer."""

    database_url = _get_database_url()

    try:
        from langgraph.checkpoint.postgres import PostgresSaver
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL checkpoint dependencies are missing. Install "
            "'langgraph-checkpoint-postgres' and 'psycopg[binary]'."
        ) from exc

    logger.info("Connecting LangGraph checkpointer to Supabase PostgreSQL.")

    try:
        with PostgresSaver.from_conn_string(database_url) as checkpointer:
            checkpointer.setup()

            logger.info("Supabase PostgreSQL checkpointer is ready.")

            yield checkpointer

    except Exception:
        logger.exception(
            "Failed while initializing or using the checkpointer."
        )
        raise


__all__ = ["get_checkpointer"]
# End of module
