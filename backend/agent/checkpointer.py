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
    """Create, initialize, and yield the Supabase-backed checkpointer.

    A connection pool replaced the single long-lived connection that
    ``PostgresSaver.from_conn_string`` keeps open. Supabase's pooler closes
    idle/terminated server connections, and with one fixed connection every
    chat after that point failed with ``psycopg.OperationalError: the
    connection is closed`` until the process restarted. ``check_connection``
    validates a connection when it is checked out and discards dead ones, so
    the graph transparently reconnects instead of returning 502.
    """

    database_url = _get_database_url()

    try:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL checkpoint dependencies are missing. Install "
            "'langgraph-checkpoint-postgres', 'psycopg[binary]' and "
            "'psycopg-pool'."
        ) from exc

    logger.info("Connecting LangGraph checkpointer to Supabase PostgreSQL.")

    pool = ConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=10,
        # Supabase's transaction pooler cannot keep prepared statements, and
        # the checkpointer manages its own transactions.
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,
            "row_factory": dict_row,
        },
        # Validate every connection on checkout and replace broken ones.
        check=ConnectionPool.check_connection,
        open=False,
    )

    try:
        pool.open(wait=True, timeout=30)
        checkpointer = PostgresSaver(pool)
        checkpointer.setup()

        logger.info("Supabase PostgreSQL checkpointer is ready.")

        yield checkpointer

    except Exception:
        logger.exception(
            "Failed while initializing or using the checkpointer."
        )
        raise
    finally:
        pool.close()


__all__ = ["get_checkpointer"]
# End of module
