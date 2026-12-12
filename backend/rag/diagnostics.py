"""Opt-in, secret-free diagnostics for the local RAG pipeline.

Enable with ``RAG_DEBUG=1``. Logs stay at INFO and only contain collection
metadata, model names, document IDs, scores, and counts. Credentials and
document bodies are never logged.
"""

from __future__ import annotations

import logging
import os

_TRUTHY = {"1", "true", "yes", "on"}


def debug_enabled() -> bool:
    return os.getenv("RAG_DEBUG", "").strip().lower() in _TRUTHY


def log_debug(logger: logging.Logger, message: str, *args) -> None:
    """Log a diagnostic line only when RAG_DEBUG is enabled."""
    if debug_enabled():
        logger.info("RAG debug: " + message, *args)
