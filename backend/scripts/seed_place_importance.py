"""Seed editorial ``importance`` / ``must_see`` columns from the data file.

Only rows whose ``external_id`` appears in ``data/place_importance.json`` are
updated; every other row and every user edit stays untouched. The whole file is
``verified: false`` until a human checks each value, and the DB metadata gains
``importance_verified: false`` so the admin UI can surface that.

Usage (from ``backend``)::

    python scripts/seed_place_importance.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select

from agent.tools.place_importance import DATA_PATH, clamp_importance
from database import SessionLocal
from models.place import Place


def load_rows() -> dict[str, dict]:
    with DATA_PATH.open(encoding="utf-8") as handle:
        payload = json.load(handle)
    rows = payload.get("places") if isinstance(payload, dict) else None
    return rows if isinstance(rows, dict) else {}


def seed(rows: dict[str, dict] | None = None) -> dict[str, int]:
    rows = load_rows() if rows is None else rows
    updated = 0
    skipped = 0
    db = SessionLocal()
    try:
        for external_id, row in rows.items():
            place = db.execute(
                select(Place).where(Place.external_id == str(external_id))
            ).scalar_one_or_none()
            if place is None:
                skipped += 1
                continue
            place.importance = clamp_importance(row.get("importance"))
            place.must_see = bool(row.get("must_see"))
            metadata = dict(place.place_metadata or {})
            metadata["importance_verified"] = False
            place.place_metadata = metadata
            updated += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return {"updated": updated, "skipped": skipped}


if __name__ == "__main__":
    print(json.dumps(seed(), ensure_ascii=False))
