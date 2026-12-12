"""Structured places -> RAG practical chunk sync (offline, no Chroma writes)."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

from rag import place_sync  # noqa: E402


def _place(**overrides):
    values = {
        "external_id": "karnak_001",
        "name": "Karnak Temple Complex",
        "name_ar": "معبد الكرنك",
        "city": "Luxor",
        "category": {"main": "historical", "subcategories": ["history"]},
        "ticket_price": {
            "egyptian_adult": {"amount": 30, "currency": "EGP"},
            "foreigner_adult": {"amount": 220.0, "currency": "EGP"},
            "egyptian_student": {"amount": 10, "currency": "EGP"},
            "foreigner_student": {"amount": 110, "currency": "EGP"},
        },
        "opening_hours": {
            day: {"open": "07:00", "close": "17:00"} for day in place_sync.WEEKDAYS
        },
        "place_metadata": {
            "raw": {
                "prices": {
                    "currency": "EGP",
                    "tickets": [
                        {
                            "name": "Inclusive: Karnak Temple + Open Museum",
                            "foreigner_adult": 220,
                            "egyptian_adult": 30,
                        },
                        {
                            "name": "Mut Temple",
                            "foreigner_adult": 50,
                            "egyptian_adult": 10,
                        },
                    ],
                    "confidence": "conflicting",
                    "note": "Some guides report a higher foreigner price.",
                    "checked_on": "2026-11-11",
                },
                "opening_hours": {
                    "daily_hours": "07:00–17:00",
                    "notes": "Sound and Light show runs separately.",
                    "hours_type": "fixed",
                },
            }
        },
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_price_block_uses_database_amounts():
    block = place_sync.build_price_block(_place())
    assert block is not None
    assert block["currency"] == "EGP"
    assert block["source"] == "places.ticket_price"
    ticket = block["tickets"][0]
    assert ticket["foreigner_adult"] == 220
    assert ticket["egyptian_adult"] == 30
    # Integral floats are normalised so the JSON never says 220.0.
    assert isinstance(ticket["foreigner_adult"], int)
    assert block["note"].startswith("Some guides")
    assert block["confidence"] == "conflicting"


def test_curated_extra_tickets_are_kept_separate_from_the_price_of_record():
    block = place_sync.build_price_block(_place())
    assert len(block["tickets"]) == 1
    assert [ticket["name"] for ticket in block["additional_tickets"]] == ["Mut Temple"]


def test_hours_block_builds_days_and_a_uniform_daily_range():
    block = place_sync.build_hours_block(_place())
    assert block["daily_hours"] == "07:00–17:00"
    assert block["days"]["friday"] == {"open": "07:00", "close": "17:00"}
    assert len(block["days"]) == 7
    assert block["notes"].startswith("Sound and Light")


def test_hours_block_describes_uneven_days_and_closures():
    hours = {
        "monday": {"open": "09:00", "close": "17:00"},
        "friday": {"open": "09:00", "close": "12:00"},
        "sunday": {"closed": True},
    }
    block = place_sync.build_hours_block(_place(opening_hours=hours))
    assert block["daily_hours"] == "Mon 09:00–17:00; Fri 09:00–12:00"
    assert block["closed_days"] == ["sunday"]


def test_place_without_prices_or_hours_has_no_practical_chunk():
    empty = _place(ticket_price={}, opening_hours={}, place_metadata={"raw": {}})
    assert place_sync.practical_content(empty) is None
    assert place_sync.build_practical_document(empty) is None


def test_document_id_and_metadata_identity():
    document = place_sync.build_practical_document(_place())
    assert document["doc_id"] == "karnak_001::practical::0"
    assert document["metadata"]["place_id"] == "karnak_001"
    assert document["metadata"]["city"] == "Luxor"
    assert document["metadata"]["collection"] == "place"
    payload = json.loads(document["content"])
    assert payload["prices"]["tickets"][0]["foreigner_adult"] == 220


def _stored(doc_id, payload, place_id="karnak_001"):
    return {
        "doc_id": doc_id,
        "content": json.dumps(payload, ensure_ascii=False),
        "metadata": {"place_id": place_id},
    }


def test_sync_detects_a_stale_price():
    place = _place()
    expected = json.loads(place_sync.practical_content(place))
    stale = json.loads(json.dumps(expected))
    stale["prices"]["tickets"][0]["foreigner_adult"] = 999
    report = place_sync._sync(
        [place],
        [_stored("karnak_001::practical::0", stale)],
        apply=False,
        store=None,
        embedder=None,
    )
    assert report.updated == ["karnak_001"]
    assert any("foreigner_adult" in issue for issue in report.mismatches)
    assert report.drift


def test_sync_reports_missing_and_orphan_places():
    place = _place()
    orphan = _place(external_id="ghost_001", name="Ghost")
    report = place_sync._sync(
        [place],
        [
            _stored(
                "ghost_001::practical::0",
                {"prices": {"currency": "EGP", "tickets": [{"name": "x", "foreigner_adult": 1}]}},
                place_id="ghost_001",
            )
        ],
        apply=False,
        store=None,
        embedder=None,
    )
    assert report.missing_in_chroma == ["karnak_001"]
    assert report.missing_in_db == ["ghost_001"]
    assert report.created == ["karnak_001"]
    assert orphan.external_id in report.missing_in_db


def test_place_without_facts_keeps_its_curated_practical_chunk():
    place = _place(ticket_price={}, opening_hours={}, place_metadata={"raw": {}})
    report = place_sync._sync(
        [place],
        [
            _stored(
                "karnak_001::practical::0",
                {"opening_hours": {"daily_hours": "Open daily except prayer times"}},
            )
        ],
        apply=False,
        store=None,
        embedder=None,
    )
    assert report.skipped_no_facts == ["karnak_001"]
    assert report.stale == []
    assert report.removed == []


def test_sync_is_clean_when_chroma_matches_the_database():
    place = _place()
    document = place_sync.build_practical_document(place)
    report = place_sync._sync(
        [place], [document], apply=False, store=None, embedder=None
    )
    assert report.unchanged == ["karnak_001"]
    assert not report.drift


def test_generated_content_is_stable_between_runs():
    place = _place()
    first = place_sync.practical_content(place)
    second = place_sync.practical_content(place)
    assert first == second
    assert first is not None

