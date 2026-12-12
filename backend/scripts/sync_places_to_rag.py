"""Sync ticket prices and opening hours from PostgreSQL into the RAG store.

The RAG chunks were originally built from a static JSON snapshot. Editing a
place through the admin API updates PostgreSQL but not Chroma, so questions
such as "how much is a Karnak ticket?" could answer with stale values.

This script regenerates only each place's ``practical`` chunk from the live
``places`` row, leaving overview/facts/accessibility prose untouched.

Usage (from ``backend``):

    python -m scripts.sync_places_to_rag --check     # read-only drift report
    python -m scripts.sync_places_to_rag --apply     # write chunks + BM25
    python -m scripts.sync_places_to_rag --check --place karnak_001

Exit codes: 0 = in sync (or applied successfully), 1 = drift found in
``--check`` mode or an error occurred.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from rag.place_sync import apply_sync, check_sync  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="report drift without writing (default)",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="regenerate the practical chunks and refresh BM25",
    )
    parser.add_argument(
        "--place",
        action="append",
        default=None,
        metavar="EXTERNAL_ID",
        help="limit the run to one external_id (repeatable)",
    )
    parser.add_argument(
        "--no-sparse-refresh",
        action="store_true",
        help="skip the in-process BM25 refresh (the API process still needs a restart)",
    )
    args = parser.parse_args(argv)

    try:
        if args.apply:
            report = apply_sync(
                args.place,
                refresh_sparse=not args.no_sparse_refresh,
            )
        else:
            report = check_sync(args.place)
    except Exception as exc:  # pragma: no cover - surfaced to the operator
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    for line in report.as_lines():
        print(line)

    if args.apply:
        if report.created or report.updated or report.removed:
            print(
                "Restart the API process so its in-memory Chroma handle and "
                "BM25 index serve the new chunks."
            )
        return 1 if report.errors else 0

    return 1 if report.drift else 0


if __name__ == "__main__":
    raise SystemExit(main())
