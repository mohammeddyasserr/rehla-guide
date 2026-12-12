"""Keep the RAG knowledge base in sync with the structured places table.

The planner reads ticket prices and opening hours from PostgreSQL, while RAG
answers questions from ChromaDB chunks. Those chunks were originally produced
from a static JSON snapshot, so an admin edit to ``places.ticket_price`` or
``places.opening_hours`` used to leave RAG answering with the old values.

This module rebuilds only the ``practical`` chunk of each place from the
database fields that the planner trusts. Curated prose (overview, facts,
accessibility) is left untouched, and curated notes from
``places.metadata.raw`` are carried over so warnings such as "official page may
lag behind" survive the sync.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence

from rag.vector_store import ChromaStore

PRACTICAL_SECTION = "practical"
SOURCE_FILE = "places_table"

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

KB_DISCLAIMER = (
    "Static knowledge, opening hours, prices and booking info. The prices and "
    "hours in this chunk are generated from the structured places table at sync "
    "time; the surrounding prose comes from the curated knowledge base."
)


@dataclass
class SyncReport:
    """What a check/apply run found and changed."""

    db_places: int = 0
    chroma_places: int = 0
    created: List[str] = field(default_factory=list)
    updated: List[str] = field(default_factory=list)
    unchanged: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    stale: List[str] = field(default_factory=list)
    skipped_no_facts: List[str] = field(default_factory=list)
    missing_in_chroma: List[str] = field(default_factory=list)
    missing_in_db: List[str] = field(default_factory=list)
    mismatches: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def drift(self) -> bool:
        return bool(
            self.created
            or self.updated
            or self.removed
            or self.stale
            or self.missing_in_chroma
            or self.missing_in_db
            or self.mismatches
            or self.errors
        )

    def as_lines(self) -> List[str]:
        lines = [
            f"db_places={self.db_places} chroma_places={self.chroma_places}",
            f"created={len(self.created)} updated={len(self.updated)} "
            f"unchanged={len(self.unchanged)} removed={len(self.removed)} "
            f"stale={len(self.stale)} skipped_no_facts={len(self.skipped_no_facts)}",
        ]
        for label, values in (
            ("created", self.created),
            ("updated", self.updated),
            ("removed", self.removed),
            ("stale", self.stale),
            ("missing_in_chroma", self.missing_in_chroma),
            ("missing_in_db", self.missing_in_db),
            ("mismatches", self.mismatches),
            ("errors", self.errors),
        ):
            for value in values:
                lines.append(f"{label}: {value}")
        return lines


def _as_number(value: Any) -> Optional[float | int]:
    if isinstance(value, dict):
        value = value.get("amount")
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _currency(value: Any) -> Optional[str]:
    if isinstance(value, dict):
        currency = value.get("currency")
        if isinstance(currency, str) and currency.strip():
            return currency.strip().upper()
    return None


def _raw_metadata(place: Any) -> Dict[str, Any]:
    metadata = getattr(place, "place_metadata", None) or {}
    if not isinstance(metadata, dict):
        return {}
    raw = metadata.get("raw")
    return raw if isinstance(raw, dict) else {}


def _category_name(place: Any) -> str:
    category = getattr(place, "category", None)
    if isinstance(category, dict):
        for key in ("main", "name", "category"):
            value = category.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""
    return str(category or "").strip()


def build_price_block(place: Any) -> Optional[Dict[str, Any]]:
    """A JSON-friendly price block built from ``place.ticket_price``."""
    ticket_price = getattr(place, "ticket_price", None) or {}
    if not isinstance(ticket_price, dict) or not ticket_price:
        return None

    raw_prices = _raw_metadata(place).get("prices")
    raw_prices = raw_prices if isinstance(raw_prices, dict) else {}
    raw_tickets = [
        ticket
        for ticket in (raw_prices.get("tickets") or [])
        if isinstance(ticket, dict)
    ]

    amounts: Dict[str, Any] = {}
    currency: Optional[str] = None
    for key in sorted(ticket_price):
        if not isinstance(key, str):
            continue
        amount = _as_number(ticket_price[key])
        if amount is None:
            continue
        amounts[key] = amount
        currency = currency or _currency(ticket_price[key])
    if not amounts:
        return None

    name = "Standard ticket"
    if raw_tickets and isinstance(raw_tickets[0].get("name"), str):
        name = raw_tickets[0]["name"].strip() or name

    block: Dict[str, Any] = {
        "currency": currency or str(raw_prices.get("currency") or "EGP").upper(),
        "tickets": [{"name": name, **amounts}],
        "checked_on": str(raw_prices.get("checked_on") or date.today().isoformat()),
        "source": "places.ticket_price",
    }
    if isinstance(raw_prices.get("confidence"), str):
        block["confidence"] = raw_prices["confidence"]
    if isinstance(raw_prices.get("note"), str) and raw_prices["note"].strip():
        block["note"] = raw_prices["note"].strip()

    # Curated multi-ticket offers (e.g. a separate temple ticket) are kept for
    # retrieval, but never mixed into the authoritative ticket above.
    extras = []
    for ticket in raw_tickets:
        ticket_name = str(ticket.get("name") or "").strip()
        if not ticket_name or ticket_name == name:
            continue
        extras.append(
            {**{key: value for key, value in ticket.items() if key != "name"}, "name": ticket_name}
        )
    if extras:
        block["additional_tickets"] = extras
    return block


def _hours_days(opening_hours: Any) -> tuple[Dict[str, Dict[str, str]], List[str]]:
    if not isinstance(opening_hours, dict):
        return {}, []
    days: Dict[str, Dict[str, str]] = {}
    closed: List[str] = []
    for day in WEEKDAYS:
        value = opening_hours.get(day)
        if not isinstance(value, dict):
            continue
        if value.get("closed"):
            closed.append(day)
            continue
        open_at = value.get("open")
        close_at = value.get("close")
        if isinstance(open_at, str) and isinstance(close_at, str) and open_at and close_at:
            days[day] = {"open": open_at, "close": close_at}
    return days, closed


def _daily_hours_text(days: Dict[str, Dict[str, str]]) -> Optional[str]:
    ranges = {(value["open"], value["close"]) for value in days.values()}
    if not ranges:
        return None
    if len(ranges) == 1:
        open_at, close_at = next(iter(ranges))
        return f"{open_at}–{close_at}"
    return "; ".join(
        f"{day[:3].title()} {value['open']}–{value['close']}"
        for day, value in days.items()
    )


def build_hours_block(place: Any) -> Optional[Dict[str, Any]]:
    """A JSON-friendly opening-hours block built from ``place.opening_hours``."""
    days, closed = _hours_days(getattr(place, "opening_hours", None))
    raw_hours = _raw_metadata(place).get("opening_hours")
    raw_hours = raw_hours if isinstance(raw_hours, dict) else {}

    if not days and not closed:
        return None

    block: Dict[str, Any] = {}
    daily = _daily_hours_text(days)
    if daily:
        block["daily_hours"] = daily
    if days:
        block["days"] = days
    if closed:
        block["closed_days"] = closed
    for key in (
        "last_entry",
        "ramadan_hours",
        "confidence",
        "checked_on",
        "verify_at",
        "hours_type",
        "notes",
    ):
        value = raw_hours.get(key)
        if isinstance(value, str) and value.strip():
            block[key] = value.strip()
        elif isinstance(value, list) and value:
            block[key] = value
    block["source"] = "places.opening_hours"
    return block


def build_practical_payload(place: Any) -> Optional[Dict[str, Any]]:
    """The JSON payload stored in a place's ``practical`` RAG chunk."""
    payload: Dict[str, Any] = {}
    hours = build_hours_block(place)
    if hours:
        payload["opening_hours"] = hours
    prices = build_price_block(place)
    if prices:
        payload["prices"] = prices
    raw = _raw_metadata(place)
    booking = raw.get("booking")
    if isinstance(booking, dict) and booking:
        payload["booking"] = booking
    return payload or None


def practical_content(place: Any) -> Optional[str]:
    payload = build_practical_payload(place)
    if payload is None:
        return None
    return json.dumps(payload, ensure_ascii=False, indent=2)


def practical_metadata(place: Any) -> Dict[str, Any]:
    raw = _raw_metadata(place)
    metadata = {
        "place_id": str(getattr(place, "external_id", "") or ""),
        "place_name": str(getattr(place, "name", "") or ""),
        "title": str(getattr(place, "name", "") or ""),
        "name_arabic": str(getattr(place, "name_ar", "") or ""),
        "city": str(getattr(place, "city", "") or ""),
        "category": _category_name(place),
        "collection": "place",
        "source_file": SOURCE_FILE,
        "kb_version": "0.6",
        "kb_disclaimer": KB_DISCLAIMER,
        "verification_status": str(raw.get("verification_status") or "unverified"),
        "last_verified": str(
            (raw.get("prices") or {}).get("checked_on")
            or (raw.get("opening_hours") or {}).get("checked_on")
            or date.today().isoformat()
        ),
    }
    return {key: value for key, value in metadata.items() if value != ""}


def practical_doc_id(place: Any) -> str:
    return f"{getattr(place, 'external_id', '')}::{PRACTICAL_SECTION}::0"


def build_practical_document(place: Any) -> Optional[Dict[str, Any]]:
    content = practical_content(place)
    if content is None:
        return None
    return {
        "doc_id": practical_doc_id(place),
        "content": content,
        "metadata": practical_metadata(place),
    }


def _stored_facts(document: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(document.get("content") or "")
    except (json.JSONDecodeError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _compare_facts(expected: Dict[str, Any], stored: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    expected_prices = expected.get("prices") or {}
    stored_prices = stored.get("prices") or {}
    if expected_prices:
        if expected_prices.get("currency") != stored_prices.get("currency"):
            issues.append(
                f"currency {stored_prices.get('currency')!r} != "
                f"{expected_prices.get('currency')!r}"
            )
        expected_ticket = (expected_prices.get("tickets") or [{}])[0]
        stored_ticket = (stored_prices.get("tickets") or [{}])[0]
        for key, value in expected_ticket.items():
            if key == "name":
                continue
            if stored_ticket.get(key) != value:
                issues.append(f"price {key}={stored_ticket.get(key)!r} != {value!r}")

    expected_hours = expected.get("opening_hours") or {}
    stored_hours = stored.get("opening_hours") or {}
    expected_days = expected_hours.get("days") or {}
    stored_days = stored_hours.get("days") or {}
    if expected_days:
        if stored_days:
            if stored_days != expected_days:
                issues.append(f"opening days {stored_days!r} != {expected_days!r}")
        else:
            daily = str(stored_hours.get("daily_hours") or "")
            for day, value in expected_days.items():
                if value["open"] not in daily or value["close"] not in daily:
                    issues.append(f"opening hours for {day} missing from {daily!r}")
        if expected_hours.get("closed_days") and stored_hours.get("closed_days") != expected_hours.get("closed_days"):
            issues.append("closed days differ")
    return issues


def _documents_by_place(documents: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for document in documents:
        metadata = document.get("metadata") or {}
        place_id = metadata.get("place_id")
        if not place_id:
            continue
        grouped.setdefault(str(place_id), []).append(document)
    return grouped


def _is_practical(document: Dict[str, Any]) -> bool:
    doc_id = str(document.get("doc_id") or "")
    return doc_id.split("::")[1:2] == [PRACTICAL_SECTION]


def load_db_places(external_ids: Optional[Iterable[str]] = None) -> List[Any]:
    """Read places from the application database (lazy import keeps tests offline)."""
    from database import SessionLocal
    from models.place import Place

    session = SessionLocal()
    try:
        query = session.query(Place)
        if external_ids:
            query = query.filter(Place.external_id.in_(list(external_ids)))
        return query.order_by(Place.external_id).all()
    finally:
        session.close()


def _sync(
    places: Sequence[Any],
    documents: Sequence[Dict[str, Any]],
    *,
    apply: bool,
    store: ChromaStore,
    embedder: Any,
) -> SyncReport:
    report = SyncReport(db_places=len(places))
    grouped = _documents_by_place(documents)
    report.chroma_places = len(grouped)

    db_ids = {str(place.external_id) for place in places}
    report.missing_in_chroma = sorted(
        str(place.external_id)
        for place in places
        if str(place.external_id) not in grouped
    )
    report.missing_in_db = sorted(set(grouped) - db_ids)

    pending: List[Dict[str, Any]] = []
    stale_ids: List[str] = []

    for place in places:
        place_id = str(place.external_id)
        expected = build_practical_document(place)
        existing = [
            document for document in grouped.get(place_id, []) if _is_practical(document)
        ]
        current = next(
            (document for document in existing if document.get("doc_id") == practical_doc_id(place)),
            None,
        )

        if expected is None:
            # No structured facts in the database. The curated chunk (if any)
            # stays untouched: it may hold honest "sources conflict / verify"
            # notes that the structured row cannot express.
            report.skipped_no_facts.append(place_id)
            continue

        if current is None:
            report.created.append(place_id)
            pending.append(expected)
            stale_ids.extend(str(document.get("doc_id")) for document in existing)
            continue

        stored = _stored_facts(current)
        if stored is None:
            report.updated.append(place_id)
            pending.append(expected)
            continue
        issues = _compare_facts(json.loads(expected["content"]), stored)
        if issues or current.get("content") != expected["content"]:
            report.updated.append(place_id)
            pending.append(expected)
            report.mismatches.extend(
                f"{place_id}: {issue}" for issue in issues
            )
            stale_ids.extend(
                str(document.get("doc_id"))
                for document in existing
                if document.get("doc_id") != expected["doc_id"]
            )
        else:
            report.unchanged.append(place_id)

    if apply and pending:
        if embedder is None:
            from rag.embeddings import get_embedder

            embedder = get_embedder()
        vectors = embedder.embed_documents([document["content"] for document in pending])
        store.upsert(
            doc_ids=[document["doc_id"] for document in pending],
            documents=[document["content"] for document in pending],
            metadatas=[document["metadata"] for document in pending],
            embeddings=vectors,
        )
        report.created = sorted(set(report.created))
        report.updated = sorted(set(report.updated))

    removable = sorted({doc_id for doc_id in stale_ids if doc_id})
    report.stale = removable
    if apply and removable:
        for start in range(0, len(removable), 100):
            store.delete(ids=removable[start : start + 100])
        report.removed = removable

    return report


def check_sync(
    external_ids: Optional[Iterable[str]] = None,
    *,
    store: Optional[ChromaStore] = None,
) -> SyncReport:
    """Report drift between the places table and Chroma without writing."""
    store = store or ChromaStore()
    places = load_db_places(external_ids)
    return _sync(
        places,
        store.get_all_documents(),
        apply=False,
        store=store,
        embedder=None,
    )


def apply_sync(
    external_ids: Optional[Iterable[str]] = None,
    *,
    store: Optional[ChromaStore] = None,
    embedder: Any = None,
    refresh_sparse: bool = True,
) -> SyncReport:
    """Write the generated ``practical`` chunks and refresh BM25."""
    store = store or ChromaStore()
    places = load_db_places(external_ids)
    report = _sync(
        places,
        store.get_all_documents(),
        apply=True,
        store=store,
        embedder=embedder,
    )

    if refresh_sparse and (report.created or report.updated or report.removed):
        from rag.retrieval.sparse import SparseIndex

        SparseIndex(store).refresh()
    return report


__all__ = [
    "SyncReport",
    "apply_sync",
    "build_hours_block",
    "build_practical_document",
    "build_practical_payload",
    "build_price_block",
    "check_sync",
    "load_db_places",
    "practical_content",
    "practical_doc_id",
    "practical_metadata",
]
