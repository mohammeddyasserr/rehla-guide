"""Access-control regression tests for admin, ingestion, and debug endpoints.

These tests use the real routers and the real Supabase role dependency. A user
token must never reach an admin/ingestion handler, and a missing token must be
rejected before any handler runs. The debug API-key endpoint is checked against
the real ``main`` application so its environment gate and admin dependency are
covered, not just the service underneath.
"""

import importlib
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from config.settings import parse_cors_origins
from database import get_db
from routes import auth as auth_route
from routes import ingestion as ingestion_route
from routes import places as places_route
from services.api_keys_rotator import APIKeyResponse
from services.auth import AuthenticatedUser, get_current_user


def _app_with(router):
    app = FastAPI()
    app.include_router(router)
    # Unauthorized requests must fail before the endpoint touches the database.
    app.dependency_overrides[get_db] = lambda: None
    return app


def _user(role):
    return AuthenticatedUser(
        user_id=uuid4(),
        claims={"app_metadata": {"role": role}},
    )


class IngestionAccessTests(unittest.TestCase):
    def setUp(self):
        self.app = _app_with(ingestion_route.router)
        self.client = TestClient(self.app)

    def _calls(self):
        batch_id = uuid4()
        return [
            self.client.post(
                "/admin/ingestion/preview",
                files={"file": ("places.json", b"{}", "application/json")},
            ),
            self.client.get("/admin/ingestion/batches"),
            self.client.get(f"/admin/ingestion/batches/{batch_id}"),
            self.client.post(f"/admin/ingestion/batches/{batch_id}/approve", json={}),
            self.client.post(f"/admin/ingestion/batches/{batch_id}/retry-sync"),
            self.client.post(f"/admin/ingestion/batches/{batch_id}/reject"),
        ]

    def test_missing_token_is_rejected_with_401(self):
        for response in self._calls():
            with self.subTest(path=response.request.url.path):
                self.assertEqual(response.status_code, 401, response.text)

    def test_user_token_is_rejected_with_403(self):
        self.app.dependency_overrides[get_current_user] = lambda: _user("user")
        for response in self._calls():
            with self.subTest(path=response.request.url.path):
                self.assertEqual(response.status_code, 403, response.text)


class AdminPlacesAccessTests(unittest.TestCase):
    def setUp(self):
        self.app = _app_with(places_route.router)
        self.client = TestClient(self.app)
        self.place_id = uuid4()

    def _calls(self):
        return [
            self.client.get("/admin/places"),
            self.client.get(f"/admin/places/{self.place_id}"),
            self.client.post(
                "/admin/places",
                json={
                    "name": "Security Test Place",
                    "city": "Cairo",
                    "category": {"main": "Landmark"},
                },
            ),
        ]

    def test_missing_token_is_rejected_with_401(self):
        for response in self._calls():
            with self.subTest(path=response.request.url.path):
                self.assertEqual(response.status_code, 401, response.text)

    def test_user_token_is_rejected_with_403(self):
        self.app.dependency_overrides[get_current_user] = lambda: _user("user")
        for response in self._calls():
            with self.subTest(path=response.request.url.path):
                self.assertEqual(response.status_code, 403, response.text)


class AdminAccountAccessTests(unittest.TestCase):
    def setUp(self):
        self.app = _app_with(auth_route.router)
        self.client = TestClient(self.app)

    def _call(self):
        return self.client.post(
            "/auth/admin/users",
            json={
                "name": "Second Admin",
                "email": "admin2@example.com",
                "password": "not-a-real-password",
            },
        )

    def test_missing_token_is_rejected_with_401(self):
        self.assertEqual(self._call().status_code, 401)

    def test_user_token_is_rejected_with_403(self):
        self.app.dependency_overrides[get_current_user] = lambda: _user("user")
        self.assertEqual(self._call().status_code, 403)


class _FakeRotator:
    """Stands in for the env-reading rotator; exposes names, never values."""

    def __init__(self, *args, **kwargs):
        self.api_keys = [SimpleNamespace(name="groq_api_contract_test")]

    def get_api(self):
        return [APIKeyResponse(name="groq_api_contract_test")]


class DebugEndpointTests(unittest.TestCase):
    def _load_main(self, enabled):
        import services.api_keys_rotator as rotator_module

        with patch.dict(
            os.environ,
            {
                "ENABLE_DEBUG_ENDPOINTS": "true" if enabled else "false",
                "SUPABASE_URL": "https://test-project.supabase.co",
                "groq_api_contract_test": "not-a-real-key-value",
            },
        ):
            with patch.object(rotator_module, "APIKeysRotator", _FakeRotator):
                import main

                return importlib.reload(main)

    def test_debug_endpoints_are_absent_by_default(self):
        main = self._load_main(False)
        self.assertNotIn("/test_api_keys", main.app.openapi()["paths"])
        response = TestClient(main.app).get("/test_api_keys")
        self.assertEqual(response.status_code, 404)

    def test_debug_api_keys_requires_admin_and_never_returns_key_values(self):
        main = self._load_main(True)
        self.assertIn("/test_api_keys", main.app.openapi()["paths"])
        client = TestClient(main.app)

        self.assertEqual(client.get("/test_api_keys").status_code, 401)

        main.app.dependency_overrides[get_current_user] = lambda: _user("user")
        self.assertEqual(client.get("/test_api_keys").status_code, 403)

        main.app.dependency_overrides[get_current_user] = lambda: _user("admin")
        response = client.get("/test_api_keys")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), [{"name": "groq_api_contract_test"}])
        self.assertEqual(set(response.json()[0]), {"name"})
        self.assertNotIn("not-a-real-key-value", response.text)


class CorsSettingsTests(unittest.TestCase):
    def test_wildcard_is_rejected_with_credentials_enabled(self):
        for raw in ("*", "http://localhost:5173, *", " https://a.example ,* "):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_cors_origins(raw)

    def test_explicit_origins_are_trimmed_and_empty_entries_ignored(self):
        self.assertEqual(
            parse_cors_origins(" http://localhost:5173 , https://app.example ,"),
            ["http://localhost:5173", "https://app.example"],
        )


if __name__ == "__main__":
    unittest.main()
