import os
import unittest

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import get_db
from routes.health import router


class FakeDatabase:
    def __init__(self, fail=False):
        self.fail = fail

    def execute(self, statement):
        if self.fail:
            raise RuntimeError("database down")
        return None


class HealthEndpointTests(unittest.TestCase):
    def make_client(self, db):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: db
        return TestClient(app)

    def test_liveness_does_not_touch_database(self):
        client = self.make_client(FakeDatabase(fail=True))
        response = client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_readiness_reports_database_failure_as_503(self):
        client = self.make_client(FakeDatabase(fail=True))
        response = client.get("/readyz")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})

    def test_readiness_reports_success(self):
        client = self.make_client(FakeDatabase())
        response = client.get("/readyz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ready"})


if __name__ == "__main__":
    unittest.main()
