"""Insert G12 extra places into the active places table.

Only rows whose ``external_id`` is missing are inserted. Existing rows (and any
user edits) are left untouched. Unknown prices/hours stay empty and every row
is marked ``verified: false``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select

from database import SessionLocal
from models.place import Place

DATA_PATH = BACKEND_DIR / "data" / "extra_places.json"


def load_extra_places() -> list[dict]:
    with DATA_PATH.open(encoding="utf-8") as handle:
        data = json.load(handle)
    places = data.get("places") if isinstance(data, dict) else None
    return places if isinstance(places, list) else []


def seed(places: list[dict] | None = None) -> dict[str, int]:
    rows = load_extra_places() if places is None else places
    inserted = 0
    skipped = 0
    db = SessionLocal()
    try:
        existing_ids = {
            str(value)
            for value in db.execute(select(Place.external_id)).scalars().all()
        }
        for record in rows:
            external_id = str(record.get("external_id") or "").strip()
            if not external_id:
                continue
            if external_id in existing_ids:
                skipped += 1
                continue
            db.add(
                Place(
                    external_id=external_id,
                    name=record["name"],
                    name_ar=record.get("name_ar"),
                    description=record.get("description"),
                    description_ar=record.get("description_ar"),
                    city=record["city"],
                    address=record.get("address"),
                    category=record.get("category") or {},
                    latitude=record.get("latitude"),
                    longitude=record.get("longitude"),
                    ticket_price=record.get("ticket_price") or {},
                    opening_hours=record.get("opening_hours") or {},
                    average_visit=record.get("average_visit"),
                    price_status="unknown",
                    hours_status="unknown",
                    is_active=True,
                    documents=[],
                    place_metadata={
                        "raw": {
                            "place_id": external_id,
                            "id": external_id,
                            "name_en": record["name"],
                            "name_ar": record.get("name_ar"),
                            "city": record["city"],
                            "category": (record.get("category") or {}).get("main"),
                            "coordinates": {
                                "lat": record.get("latitude"),
                                "lng": record.get("longitude"),
                                "accuracy": record.get("coordinate_accuracy"),
                            },
                            "prices": {},
                            "opening_hours": {},
                        },
                        "sub_area": record.get("sub_area"),
                        "flags": {
                            "verification_status": "unverified",
                            "verified": False,
                            "data_note": (
                                "G12 seed: name/city/location only; price, hours, "
                                "duration, address, and description are unknown."
                            ),
                        },
                    },
                )
            )
            inserted += 1
            existing_ids.add(external_id)
        db.commit()
    finally:
        db.close()
    return {"inserted": inserted, "skipped": skipped, "total": len(rows)}


if __name__ == "__main__":
    print(seed())
