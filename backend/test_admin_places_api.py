import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import get_db
from models.place import Place
from routes import places as places_route
from services.auth import AuthenticatedUser, get_current_user


VALID_PLACE = {
    "name": "Cairo Tower",
    "description": "Observation tower overlooking Cairo.",
    "city": "Cairo",
    "address": "Zamalek, Cairo",
    "category": {"main": "Entertainment", "subcategories": ["Landmark", "Observation Deck"]},
    "latitude": 30.0454,
    "longitude": 31.2247,
    "ticket_price": {
        "egyptian_adult": {"amount": 100, "currency": "EGP"},
        "egyptian_child": {"amount": 50, "currency": "EGP"},
    },
    "opening_hours": {
        "monday": {"open": "09:00", "close": "17:00"},
        "friday": {"open": "09:00", "close": "17:00"},
    },
    "is_active": True,
    "average_visit": 60,
}


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def order_by(self, *_):
        return self

    def all(self):
        return sorted(self.rows, key=lambda place: place.name)


class FakeDatabase:
    def __init__(self):
        self.added = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, item):
        self.added.append(item)
        if isinstance(item, Place):
            self.places[item.id] = item

    @property
    def places(self):
        if not hasattr(self, "_places"):
            self._places = {}
        return self._places

    def get(self, model, item_id):
        return self.places.get(item_id)

    def query(self, model):
        return FakeQuery(list(self.places.values()))

    def flush(self):
        pass

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def delete(self, item):
        self.deleted_items = getattr(self, "deleted_items", [])
        self.deleted_items.append(item)
        self.places.pop(item.id, None)


class FakeIndexer:
    def __init__(self, fail_on_build=None, **kwargs):
        self.build_count = 0
        self.fail_on_build = fail_on_build
        self.deleted_sources = []

    def build(self, pdf_file):
        self.build_count += 1
        if self.build_count == self.fail_on_build:
            raise RuntimeError("simulated indexing failure")
        return SimpleNamespace(total_docs=2, embedded_docs=2)

    def delete_source(self, source_file):
        self.deleted_sources.append(source_file)


class AdminPlacesApiTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.app = FastAPI()
        self.app.include_router(places_route.router)
        self.app.state.global_embedder = object()
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.admin_user = AuthenticatedUser(
            user_id=uuid4(),
            claims={"app_metadata": {"role": "admin"}},
        )
        self.app.dependency_overrides[get_current_user] = lambda: self.admin_user
        self.client = TestClient(self.app)
        self.uploaded_paths = []
        self.deleted_paths = []

        self.indexer = FakeIndexer()
        self.indexer_patch = patch.object(places_route, "KBIndexer", return_value=self.indexer)
        self.upload_patch = patch.object(
            places_route,
            "upload_pdf",
            side_effect=lambda path, content: self.uploaded_paths.append(path) or path,
        )
        self.delete_patch = patch.object(
            places_route,
            "delete_pdf",
            side_effect=lambda path: self.deleted_paths.append(path),
        )
        self.download_patch = patch.object(
            places_route,
            "download_pdf",
            side_effect=lambda path: SimpleNamespace(content=b"%PDF-1.7 backup"),
        )
        self.indexer_patch.start()
        self.upload_patch.start()
        self.delete_patch.start()
        self.download_patch.start()
        self.addCleanup(self.indexer_patch.stop)
        self.addCleanup(self.upload_patch.stop)
        self.addCleanup(self.delete_patch.stop)
        self.addCleanup(self.download_patch.stop)

    def _create_place(self):
        return self._create_place_with(VALID_PLACE)

    def _create_place_with(self, payload):
        return self.client.post("/admin/places", json=payload)

    def _upload(self, place_id, filenames=("guide-one.pdf", "guide-two.pdf")):
        files = [
            ("files", (filename, b"%PDF-1.7 sample", "application/pdf"))
            for filename in filenames
        ]
        return self.client.post(
            f"/admin/places/{place_id}/documents",
            files=files,
        )

    def test_create_place_accepts_json_without_uploading_files(self):
        response = self._create_place()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["documents"], [])
        self.assertEqual(self.db.commits, 1)
        self.assertEqual(self.db.rollbacks, 0)
        self.assertEqual(self.uploaded_paths, [])
        self.assertEqual(self.db.added[0].opening_hours.keys(), {"monday", "friday"})

    def test_create_place_persists_external_id_bilingual_fields_and_statuses(self):
        payload = {
            **VALID_PLACE,
            "external_id": "citadel_001",
            "name_ar": "قلعة صلاح الدين",
            "description_ar": "قلعة تاريخية في القاهرة.",
            "price_status": "known",
            "hours_status": "derived",
        }

        response = self._create_place_with(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["external_id"], "citadel_001")
        place = self.db.added[0]
        self.assertEqual(place.name_ar, "قلعة صلاح الدين")
        self.assertEqual(place.description_ar, "قلعة تاريخية في القاهرة.")
        self.assertEqual(place.price_status, "known")
        self.assertEqual(place.hours_status, "derived")

    def test_create_place_generates_external_id_when_omitted(self):
        response = self._create_place()

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["external_id"].startswith("admin:"))

    def test_upload_multiple_pdfs_and_persist_filenames(self):
        create_response = self._create_place()
        place_id = create_response.json()["id"]

        response = self._upload(place_id)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["documents"], ["guide-one.pdf", "guide-two.pdf"])
        self.assertEqual(response.json()["uploaded_files"], 2)
        self.assertEqual(response.json()["indexed_chunks"], 4)
        self.assertEqual(self.db.commits, 2)
        self.assertEqual(self.db.rollbacks, 0)
        self.assertEqual(len(self.uploaded_paths), 2)

    def test_later_index_failure_rolls_back_database_storage_and_index(self):
        place_id = self._create_place().json()["id"]
        self.indexer.fail_on_build = 2

        response = self._upload(place_id)

        self.assertEqual(response.status_code, 502)
        self.assertEqual(self.db.commits, 1)
        self.assertEqual(self.db.rollbacks, 1)
        self.assertEqual(len(self.deleted_paths), 2)
        self.assertEqual(len(self.indexer.deleted_sources), 2)

    def test_non_admin_cannot_create_place(self):
        self.app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            user_id=uuid4(),
            claims={"app_metadata": {"role": "user"}},
        )

        response = self._create_place()

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.db.commits, 0)
        self.assertEqual(self.uploaded_paths, [])

    def test_upload_rejects_pdf_over_the_configured_size_limit(self):
        place_id = self._create_place().json()["id"]

        with patch.object(places_route, "MAX_PDF_BYTES", 8):
            response = self.client.post(
                f"/admin/places/{place_id}/documents",
                files=[("files", ("too-large.pdf", b"%PDF-1.7 too large", "application/pdf"))],
            )

        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.uploaded_paths, [])
        self.assertEqual(len(self.indexer.deleted_sources), 0)

    def test_upload_requires_existing_place(self):
        response = self._upload(str(uuid4()))

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.uploaded_paths, [])

    def test_get_place_returns_place_info(self):
        place_id = self._create_place().json()["id"]

        response = self.client.get(f"/admin/places/{place_id}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "Cairo Tower")

    def test_patch_place_updates_only_supplied_fields(self):
        place_id = self._create_place().json()["id"]

        response = self.client.patch(
            f"/admin/places/{place_id}",
            json={"name": "  New Cairo Tower  ", "is_active": False},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "New Cairo Tower")
        self.assertFalse(response.json()["is_active"])
        self.assertEqual(response.json()["city"], "Cairo")

    def test_patch_place_rejects_invalid_opening_day(self):
        place_id = self._create_place().json()["id"]

        response = self.client.patch(
            f"/admin/places/{place_id}",
            json={"opening_hours": {"noday": {"open": "09:00", "close": "17:00"}}},
        )

        self.assertEqual(response.status_code, 422)

    def test_delete_one_place_document(self):
        place_id = self._create_place().json()["id"]
        place = self.db.places[UUID(place_id)]
        place.documents = ["guide.pdf", "keep.pdf"]

        response = self.client.delete(f"/admin/places/{place_id}/documents/guide.pdf")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deleted_document"], "guide.pdf")
        self.assertEqual(place.documents, ["keep.pdf"])
        self.assertEqual(len(self.deleted_paths), 1)
        self.assertEqual(len(self.indexer.deleted_sources), 1)

    def test_delete_place_removes_row_and_all_documents(self):
        place_id = self._create_place().json()["id"]
        place = self.db.places[UUID(place_id)]
        place.documents = ["guide-one.pdf", "guide-two.pdf"]

        response = self.client.delete(f"/admin/places/{place_id}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": place_id, "status": "deleted"})
        self.assertNotIn(UUID(place_id), self.db.places)
        self.assertEqual(len(self.deleted_paths), 2)
        self.assertEqual(len(self.indexer.deleted_sources), 2)

    def test_get_update_and_delete_require_existing_place(self):
        missing_id = str(uuid4())

        get_response = self.client.get(f"/admin/places/{missing_id}")
        patch_response = self.client.patch(f"/admin/places/{missing_id}", json={"name": "Missing"})
        delete_response = self.client.delete(f"/admin/places/{missing_id}")

        self.assertEqual(get_response.status_code, 404)
        self.assertEqual(patch_response.status_code, 404)
        self.assertEqual(delete_response.status_code, 404)

    def test_list_places_returns_only_id_name_and_city(self):
        self._create_place()
        second_place = {**VALID_PLACE, "name": "Abdeen Palace", "city": "Cairo"}
        self.client.post("/admin/places", json=second_place)

        response = self.client.get("/admin/places")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([place["name"] for place in response.json()], ["Abdeen Palace", "Cairo Tower"])
        self.assertEqual(set(response.json()[0]), {"id", "name", "city"})


if __name__ == "__main__":
    unittest.main()
