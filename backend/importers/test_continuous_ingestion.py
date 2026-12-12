"""Regression tests for continuous dataset ingestion.

These tests use an in-memory SQLite database and a fake Chroma synchronizer.
No production database, storage, or Chroma collection is ever touched.
"""

from __future__ import annotations

import io
import json
import os
from datetime import time
from uuid import UUID, uuid4

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import get_db
from importers.formats import parse_dataset
from models.ingestion import IngestionBatch, IngestionItem
from models.place import Place
from routes import ingestion as ingestion_route
from routes import places as places_route
from services.auth import AuthenticatedUser, get_current_user

PLACES_DDL = """
CREATE TABLE places (
    id CHAR(32) PRIMARY KEY,
    external_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    name_ar TEXT,
    description TEXT,
    description_ar TEXT,
    city TEXT NOT NULL,
    address TEXT,
    category JSON,
    latitude FLOAT,
    longitude FLOAT,
    ticket_price JSON,
    opening_hours JSON,
    average_visit INTEGER,
    importance INTEGER,
    must_see BOOLEAN,
    metadata JSON NOT NULL,
    price_status TEXT NOT NULL,
    hours_status TEXT NOT NULL,
    documents JSON NOT NULL,
    is_active BOOLEAN
)
"""


class FakeSync:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0
        self.records = []

    def sync(self, records, *, batch_id, source_sha256):
        self.calls += 1
        self.records = list(records)
        if self.fail:
            raise RuntimeError("simulated isolated Chroma outage")
        return {"indexed": len(self.records), "collection": "rehlaai_ingestion_dev"}


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with engine.begin() as connection:
        connection.execute(text(PLACES_DDL))
    IngestionBatch.__table__.create(engine)
    IngestionItem.__table__.create(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    db = Session()
    app = FastAPI()
    app.include_router(ingestion_route.router)
    app.include_router(places_route.router)
    app.state.ingestion_sync_client = FakeSync()
    app.dependency_overrides[get_db] = lambda: db
    admin = AuthenticatedUser(user_id=uuid4(), claims={"app_metadata": {"role": "admin"}})
    app.dependency_overrides[get_current_user] = lambda: admin
    client = TestClient(app)
    try:
        yield type(
            "Env",
            (),
            {
                "engine": engine,
                "Session": Session,
                "db": db,
                "app": app,
                "client": client,
                "admin": admin,
                "sync": app.state.ingestion_sync_client,
            },
        )
    finally:
        db.close()
        engine.dispose()


def _raw_place(**overrides):
    place = {
        "place_id": "place_001",
        "name_en": "Place One",
        "name_ar": "مكان واحد",
        "description_en": "A historical place.",
        "description_ar": "مكان تاريخي.",
        "city": "Cairo",
        "category": "historical",
        "coordinates": {"lat": 30.045, "lng": 31.235},
        "recommended_duration_minutes": 120,
        "prices": {
            "currency": "EGP",
            "confidence": "known",
            "tickets": [
                {
                    "name": "Standard entry",
                    "egyptian_adult": 100,
                    "foreigner_adult": 500,
                }
            ],
        },
        "opening_hours": {
            "daily_hours": "09:00-17:00",
            "confidence": "parsed",
            "hours_type": "parsed",
            "closed_days": [],
        },
    }
    place.update(overrides)
    return place


def _dataset(*places):
    return json.dumps(
        {"_meta": {"project": "test", "version": "1"}, "places": list(places)},
        ensure_ascii=False,
    ).encode("utf-8")


def _upload(client, content: bytes, filename: str = "places.json"):
    return client.post(
        "/admin/ingestion/preview",
        files={"file": (filename, content, "application/octet-stream")},
    )


def _seed_place(db, **overrides):
    place = Place(
        id=uuid4(),
        external_id=overrides.pop("external_id", "place_001"),
        name=overrides.pop("name", "Place One"),
        name_ar=overrides.pop("name_ar", "مكان واحد"),
        description=overrides.pop("description", "A historical place."),
        description_ar=overrides.pop("description_ar", "مكان تاريخي."),
        city=overrides.pop("city", "Cairo"),
        address=None,
        category={"main": "historical", "subcategories": []},
        latitude=overrides.pop("latitude", 30.045),
        longitude=overrides.pop("longitude", 31.235),
        ticket_price=overrides.pop(
            "ticket_price",
            {
                "egyptian_adult": {"amount": 100, "currency": "EGP"},
                "foreigner_adult": {"amount": 500, "currency": "EGP"},
            },
        ),
        opening_hours=overrides.pop(
            "opening_hours",
            {day: {"open": "09:00", "close": "17:00"} for day in (
                "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
            )},
        ),
        average_visit=overrides.pop("average_visit", 120),
        documents=[],
        is_active=overrides.pop("is_active", True),
        price_status=overrides.pop("price_status", "known"),
        hours_status=overrides.pop("hours_status", "derived"),
        place_metadata=overrides.pop("place_metadata", {}),
        **overrides,
    )
    db.add(place)
    db.commit()
    return place


def test_repeated_upload_is_idempotent_and_preview_writes_no_places(env):
    content = _dataset(_raw_place())

    first = _upload(env.client, content)
    second = _upload(env.client, content)

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["batch_id"] == second.json()["batch_id"]
    assert second.json()["idempotent_replay"] is True
    assert env.db.query(Place).count() == 0
    assert env.db.query(IngestionItem).count() == 1
    assert first.json()["report"]["summary"]["places_normalized"] == 1

    history = env.client.get("/admin/ingestion/batches").json()
    assert len(history) == 1
    assert history[0]["batch_id"] == first.json()["batch_id"]
    assert env.client.get(f"/admin/ingestion/batches/{first.json()['batch_id']}").status_code == 200

    approved = env.client.post(f"/admin/ingestion/batches/{first.json()['batch_id']}/approve")

    assert approved.status_code == 200
    assert approved.json()["status"] == "applied"
    assert approved.json()["sync_status"] == "in_sync"
    assert env.db.query(Place).count() == 1
    assert env.db.query(Place).first().is_active is False

    # Approving again is a no-op: it neither duplicates places nor re-syncs.
    repeat_approval = env.client.post(
        f"/admin/ingestion/batches/{first.json()['batch_id']}/approve"
    )
    assert repeat_approval.status_code == 200
    assert repeat_approval.json()["status"] == "applied"
    assert env.db.query(Place).count() == 1
    assert env.sync.calls == 1

    # Re-uploading the same bytes after apply returns the same applied batch
    # and does not create a second place.
    replay = _upload(env.client, content)
    assert replay.json()["batch_id"] == first.json()["batch_id"]
    assert replay.json()["idempotent_replay"] is True
    assert env.db.query(Place).count() == 1


def test_conflicts_are_flagged_and_keep_existing_unless_resolved(env):
    _seed_place(env.db)
    content = _dataset(
        _raw_place(
            description_en="A completely different description.",
            prices={
                "currency": "EGP",
                "confidence": "known",
                "tickets": [{"name": "Standard entry", "egyptian_adult": 200, "foreigner_adult": 900}],
            },
            opening_hours={
                "daily_hours": "10:00-18:00",
                "confidence": "parsed",
                "hours_type": "parsed",
                "closed_days": [],
            },
        )
    )

    preview = _upload(env.client, content)
    detail = preview.json()
    item = detail["items"][0]

    assert item["action"] == "conflict"
    conflict_types = {conflict["type"] for conflict in item["conflicts"]}
    assert {"price_conflict", "hours_conflict", "description_conflict"} <= conflict_types

    approved = env.client.post(f"/admin/ingestion/batches/{detail['batch_id']}/approve")
    assert approved.status_code == 200

    place = env.db.query(Place).filter_by(external_id="place_001").one()
    assert place.description == "A historical place."
    assert place.ticket_price["egyptian_adult"]["amount"] == 100
    assert place.opening_hours["monday"] == {"open": "09:00", "close": "17:00"}


def test_coordinate_conflicts_are_flagged_and_keep_existing(env):
    _seed_place(env.db)
    content = _dataset(_raw_place(coordinates={"lat": 31.111, "lng": 30.222}))

    preview = _upload(env.client, content).json()
    item = preview["items"][0]

    assert item["action"] == "conflict"
    assert any(conflict["type"] == "coordinates_conflict" for conflict in item["conflicts"])

    approved = env.client.post(f"/admin/ingestion/batches/{preview['batch_id']}/approve")
    assert approved.status_code == 200
    place = env.db.query(Place).filter_by(external_id="place_001").one()
    assert place.latitude == 30.045
    assert place.longitude == 31.235


def test_explicit_resolution_applies_conflicting_changes(env):
    _seed_place(env.db)
    content = _dataset(
        _raw_place(
            description_en="Reviewed new description.",
            prices={
                "currency": "EGP",
                "confidence": "known",
                "tickets": [{"name": "Standard entry", "egyptian_adult": 250, "foreigner_adult": 950}],
            },
            opening_hours={
                "daily_hours": "11:00-19:00",
                "confidence": "parsed",
                "hours_type": "parsed",
                "closed_days": [],
            },
        )
    )
    preview = _upload(env.client, content).json()
    batch_id = preview["batch_id"]

    approved = env.client.post(
        f"/admin/ingestion/batches/{batch_id}/approve",
        json={
            "decisions": {
                "place_001": {
                    "resolutions": {
                        "description": "incoming",
                        "ticket_price": "incoming",
                        "opening_hours": "incoming",
                    }
                }
            }
        },
    )

    assert approved.status_code == 200
    place = env.db.query(Place).filter_by(external_id="place_001").one()
    assert place.description == "Reviewed new description."
    assert place.ticket_price["egyptian_adult"]["amount"] == 250
    assert place.opening_hours["monday"] == {"open": "11:00", "close": "19:00"}


def test_manually_verified_values_are_preserved_and_overrides_are_audited(env):
    place = _seed_place(env.db)
    verified = env.client.post(
        f"/admin/places/{place.id}/verify",
        json={"fields": ["ticket_price"]},
    )
    assert verified.status_code == 200
    assert verified.json()["verified_fields"] == ["ticket_price"]

    content = _dataset(
        _raw_place(
            prices={
                "currency": "EGP",
                "confidence": "known",
                "tickets": [{"name": "Standard entry", "egyptian_adult": 999, "foreigner_adult": 999}],
            }
        )
    )
    preview = _upload(env.client, content).json()
    item = preview["items"][0]
    assert item["manual_verified"] is True
    assert any(conflict["type"] == "manual_verification" for conflict in item["conflicts"])

    approved = env.client.post(f"/admin/ingestion/batches/{preview['batch_id']}/approve")
    assert approved.status_code == 200
    env.db.refresh(place)
    assert place.ticket_price["egyptian_adult"]["amount"] == 100
    assert place.place_metadata["manual_verified"] is True
    assert "ticket_price" in place.place_metadata["verified_fields"]

    # A second, explicitly approved upload may replace the verified value, but
    # the decision is recorded in metadata rather than applied silently.
    content2 = _dataset(
        _raw_place(
            prices={
                "currency": "EGP",
                "confidence": "known",
                "tickets": [{"name": "Standard entry", "egyptian_adult": 777, "foreigner_adult": 777}],
            }
        )
    )
    preview2 = _upload(env.client, content2).json()
    approved2 = env.client.post(
        f"/admin/ingestion/batches/{preview2['batch_id']}/approve",
        json={"decisions": {"place_001": {"resolutions": {"ticket_price": "incoming"}}}},
    )
    assert approved2.status_code == 200
    env.db.refresh(place)
    assert place.ticket_price["egyptian_adult"]["amount"] == 777
    assert place.place_metadata["ingestion"]["manual_overrides"][0]["field"] == "ticket_price"
    assert place.place_metadata["manual_verified"] is True


def test_partial_manual_verification_only_protects_selected_fields(env):
    place = _seed_place(env.db)
    verified = env.client.post(
        f"/admin/places/{place.id}/verify",
        json={"fields": ["ticket_price"]},
    )
    assert verified.status_code == 200

    content = _dataset(_raw_place(name_ar="اسم محدث"))
    preview = _upload(env.client, content).json()
    item = preview["items"][0]

    # ticket_price is unchanged, so the only difference is the non-verified
    # name_ar field and it is a safe, reviewable change rather than a conflict.
    assert item["action"] == "update"
    assert {change["field"] for change in item["changes"]} == {"name_ar"}
    assert item["conflicts"] == []

    approved = env.client.post(f"/admin/ingestion/batches/{preview['batch_id']}/approve")
    assert approved.status_code == 200
    env.db.refresh(place)
    assert place.name_ar == "اسم محدث"


def test_whole_record_verification_protects_every_field(env):
    place = _seed_place(env.db)
    verified = env.client.post(f"/admin/places/{place.id}/verify", json={})
    assert verified.status_code == 200
    assert verified.json()["manual_verified"] is True

    content = _dataset(_raw_place(description_en="An unapproved replacement."))
    preview = _upload(env.client, content).json()
    item = preview["items"][0]

    assert item["action"] == "conflict"
    assert item["manual_verified"] is True
    assert any(conflict["type"] == "manual_verification" for conflict in item["conflicts"])

    approved = env.client.post(f"/admin/ingestion/batches/{preview['batch_id']}/approve")
    assert approved.status_code == 200
    env.db.refresh(place)
    assert place.description == "A historical place."


def test_duplicate_rows_inside_one_upload_are_reported(env):
    content = _dataset(
        _raw_place(),
        _raw_place(name_en="Place One Copy"),
    )

    preview = _upload(env.client, content).json()

    assert preview["counts"]["upload_duplicates"] == 1
    assert preview["counts"]["total"] == 1
    assert any("Duplicate record" in warning for warning in preview["report"]["warnings"])


def test_duplicate_places_are_detected_and_skipped_by_default(env):
    _seed_place(env.db, external_id="existing_001", name="Museum One", city="Cairo")
    content = _dataset(
        _raw_place(
            place_id="new_002",
            name_en="Museum One",
            city="Cairo",
            description_en="A duplicate-looking record.",
        )
    )

    preview = _upload(env.client, content).json()
    item = preview["items"][0]
    assert item["action"] == "duplicate"
    assert item["existing_external_id"] == "existing_001"
    assert item["conflicts"][0]["type"] == "duplicate_place"

    approved = env.client.post(f"/admin/ingestion/batches/{preview['batch_id']}/approve")
    assert approved.status_code == 200
    assert env.db.query(Place).filter_by(external_id="new_002").count() == 0


def test_failed_chroma_sync_is_recorded_and_retryable(env):
    env.sync.fail = True
    content = _dataset(_raw_place(place_id="retry_001"))
    preview = _upload(env.client, content).json()

    approved = env.client.post(f"/admin/ingestion/batches/{preview['batch_id']}/approve")

    assert approved.status_code == 200
    detail = approved.json()
    assert detail["status"] == "applied"
    assert detail["postgres_status"] == "succeeded"
    assert detail["sync_status"] == "failed"
    assert detail["chroma_status"] == "failed"
    assert "simulated isolated Chroma outage" in detail["sync_error"]
    # PostgreSQL is authoritative and the approved row is not rolled back.
    assert env.db.query(Place).filter_by(external_id="retry_001").count() == 1

    env.sync.fail = False
    retried = env.client.post(f"/admin/ingestion/batches/{preview['batch_id']}/retry-sync")

    assert retried.status_code == 200
    assert retried.json()["sync_status"] == "in_sync"
    assert retried.json()["chroma_status"] == "succeeded"
    assert retried.json()["retry_count"] == 1
    assert env.sync.calls == 2


def test_invalid_upload_creates_a_failed_history_report(env):
    response = _upload(env.client, b"{not valid json", "broken.json")

    assert response.status_code == 201
    detail = response.json()
    assert detail["status"] == "failed"
    assert detail["report"]["errors"]
    assert env.db.query(Place).count() == 0


def test_non_admin_cannot_preview(env):
    env.app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id=uuid4(),
        claims={"app_metadata": {"role": "user"}},
    )

    response = _upload(env.client, _dataset(_raw_place()))

    assert response.status_code == 403
    assert env.db.query(IngestionBatch).count() == 0


def test_legacy_cli_apply_never_overwrites_existing_places(monkeypatch):
    import sqlalchemy

    from importers import run as run_module
    from importers.normalize import NormalizationResult

    class FakeResult:
        def __init__(self, rowcount):
            self.rowcount = rowcount

    class FakeConnection:
        def __init__(self):
            self.statements = []

        def execute(self, statement, parameters):
            self.statements.append((str(statement), parameters))
            return FakeResult(1 if parameters["external_id"] == "new_001" else 0)

    class FakeBegin:
        def __init__(self, connection):
            self.connection = connection

        def __enter__(self):
            return self.connection

        def __exit__(self, *_exc):
            return False

    class FakeEngine:
        def __init__(self):
            self.connection = FakeConnection()

        def begin(self):
            return FakeBegin(self.connection)

    engine = FakeEngine()
    monkeypatch.setattr(sqlalchemy, "create_engine", lambda _url: engine)
    monkeypatch.setenv("REHLA_STAGING_CONFIRMED", "1")
    monkeypatch.setenv("REHLA_STAGING_DATABASE_URL", "postgresql://staging.example/rehla")
    # Keep the test hermetic: a developer .env may pin a real staging identity.
    monkeypatch.setenv("REHLA_STAGING_EXPECTED_HOST", "staging.example")
    monkeypatch.setenv("REHLA_STAGING_EXPECTED_DATABASE", "rehla")
    monkeypatch.setenv("DATABASE_URL", "postgresql://production.example/rehla")

    def normalized(external_id):
        return {
            "external_id": external_id,
            "name": f"Place {external_id}",
            "name_ar": None,
            "description": None,
            "description_ar": None,
            "city": "Cairo",
            "address": None,
            "category": {"main": "museum", "subcategories": []},
            "latitude": None,
            "longitude": None,
            "ticket_price": {},
            "opening_hours": {},
            "average_visit": None,
            "documents": [],
            "place_metadata": {},
            "price_status": "unknown",
            "hours_status": "unknown",
        }

    result = NormalizationResult(places=[normalized("existing_001"), normalized("new_001")])
    inserted, skipped = run_module._apply_places(result, batch_id="batch-1")

    assert (inserted, skipped) == (1, 1)
    assert "ON CONFLICT (external_id) DO NOTHING" in engine.connection.statements[0][0]


def test_csv_upload_parses_flat_prices_and_hours(env):
    csv_content = (
        "external_id,name,name_ar,description,city,category,latitude,longitude,"
        "egyptian_adult,foreigner_adult,currency,price_status,"
        "monday_open,monday_close\n"
        "csv_001,CSV Place,مكان,From CSV,Cairo,museum,30.0,31.0,50,250,EGP,known,09:00,17:00\n"
    ).encode("utf-8")
    dataset = parse_dataset("places.csv", csv_content)
    place = dataset["places"][0]
    assert place["place_id"] == "csv_001"
    assert place["prices"]["tickets"][0]["egyptian_adult"] == 50
    assert place["opening_hours"]["daily_hours"] == "09:00-17:00"

    preview = _upload(env.client, csv_content, "places.csv")
    assert preview.status_code == 201
    assert preview.json()["source_format"] == "csv"
    assert preview.json()["items"][0]["external_id"] == "csv_001"


def test_excel_upload_when_openpyxl_is_available(env):
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append([
        "external_id", "name", "description", "city", "category",
        "latitude", "longitude", "egyptian_adult", "foreigner_adult",
        "currency", "price_status", "daily_hours", "hours_confidence", "hours_type",
    ])
    sheet.append([
        "xlsx_001", "Excel Place", "From Excel", "Cairo", "museum",
        30.0, 31.0, 75, 300, "EGP", "known", "09:00-17:00", "parsed", "parsed",
    ])
    buffer = io.BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()

    preview = _upload(env.client, content, "places.xlsx")

    assert preview.status_code == 201
    detail = preview.json()
    assert detail["source_format"] == "xlsx"
    assert detail["items"][0]["external_id"] == "xlsx_001"


def test_excel_time_cells_are_formatted_as_hh_mm():
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append([
        "external_id", "name", "city", "category",
        "monday_open", "monday_close", "hours_confidence",
    ])
    sheet.append([
        "xlsx_time_001", "Excel Time Place", "Cairo", "museum",
        time(9, 0), time(17, 0), "parsed",
    ])
    buffer = io.BytesIO()
    workbook.save(buffer)

    dataset = parse_dataset("places.xlsx", buffer.getvalue())
    hours = dataset["places"][0]["opening_hours"]

    assert hours["daily_hours"] == "09:00-17:00"
    assert hours["hours_type"] == "parsed"
