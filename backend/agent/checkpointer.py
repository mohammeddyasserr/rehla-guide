"""Supabase PostgreSQL checkpointer for Rehla Guide's LangGraph.

Supabase provides a managed PostgreSQL database, so LangGraph checkpoints
are stored directly in that database using PostgresSaver.

Configuration:
    SUPABASE_DB_URL=postgresql://...

Use the connection string copied from:
    Supabase Dashboard -> Connect -> Connection string

For a long-running Python agent service, prefer the Direct connection or
Session pooler connection string. Keep this checkpointer context open for
the lifetime of the compiled graph/application.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Iterator

logger = logging.getLogger(__name__)


def _get_database_url() -> str:
    """Get and validate the Supabase PostgreSQL connection string."""
    database_url = os.getenv("SUPABASE_URL")

    if not database_url:
        raise RuntimeError(
            "SUPABASE_URL is not configured. Add the PostgreSQL "
            "connection string from your Supabase project to the agent "
            "service environment."
        )

    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError(
            "SUPABASE_URL must be a PostgreSQL connection string."
        )

    return database_url


@contextmanager
def get_checkpointer() -> Iterator[object]:
    """Create, initialize, and yield the Supabase-backed checkpointer.

    Example:
        with get_checkpointer() as checkpointer:
            graph = builder.compile(checkpointer=checkpointer)
            result = graph.invoke(
                input_data,
                config={
                    "configurable": {
                        "thread_id": conversation_id,
                    }
                },
            )

    Important:
        The context must remain open while the graph is being used because
        PostgresSaver owns a live PostgreSQL connection.
    """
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
            # Creates the checkpoint tables and applies pending migrations.
            # Safe to call during application startup.
            checkpointer.setup()

            logger.info("Supabase PostgreSQL checkpointer is ready.")
            yield checkpointer

    except Exception:
        # Log the failure for operators, but do not expose the connection
        # string or database credentials in logs or user-facing errors.
        logger.exception("Failed while initializing or using the checkpointer.")
        raise


__all__ = ["get_checkpointer"]