import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from services.auth import AuthenticatedUser, get_current_user
from services.rate_limit import (
    InMemoryRateLimiter,
    auth_rate_limit,
    build_rate_limiter_from_env,
    rate_limited_chat_user,
)


class InMemoryRateLimiterTests(unittest.TestCase):
    def test_fixed_window_allows_limit_then_returns_retry_after(self):
        now = [100.0]
        limiter = InMemoryRateLimiter(clock=lambda: now[0])

        first = limiter.hit("chat:user:1", limit=2, window_seconds=60)
        second = limiter.hit("chat:user:1", limit=2, window_seconds=60)
        third = limiter.hit("chat:user:1", limit=2, window_seconds=60)

        self.assertTrue(first.allowed)
        self.assertEqual(first.remaining, 1)
        self.assertTrue(second.allowed)
        self.assertEqual(second.remaining, 0)
        self.assertFalse(third.allowed)
        self.assertEqual(third.retry_after, 60)

        now[0] = 161.0
        reset = limiter.hit("chat:user:1", limit=2, window_seconds=60)
        self.assertTrue(reset.allowed)
        self.assertEqual(reset.remaining, 1)

    def test_keys_are_isolated(self):
        limiter = InMemoryRateLimiter(clock=lambda: 100.0)
        self.assertTrue(limiter.hit("a", limit=1, window_seconds=60).allowed)
        self.assertTrue(limiter.hit("b", limit=1, window_seconds=60).allowed)
        self.assertFalse(limiter.hit("a", limit=1, window_seconds=60).allowed)


class RateLimitDependencyTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()

        @app.get("/limited")
        def limited(_rate_limit: None = Depends(auth_rate_limit)):
            return {"ok": True}

        app.state.rate_limiter = InMemoryRateLimiter()
        self.client = TestClient(app)

    def test_third_request_with_limit_two_returns_429(self):
        with patch.dict(os.environ, {"RATE_LIMIT_AUTH_PER_MINUTE": "2"}, clear=False):
            self.assertEqual(self.client.get("/limited").status_code, 200)
            self.assertEqual(self.client.get("/limited").status_code, 200)
            response = self.client.get("/limited")
            self.assertEqual(response.status_code, 429)
            self.assertGreaterEqual(int(response.headers["Retry-After"]), 1)


class ChatRateLimitDependencyTests(unittest.TestCase):
    def setUp(self):
        from uuid import uuid4

        app = FastAPI()

        @app.get("/chat-limited")
        def chat_limited(user: AuthenticatedUser = Depends(rate_limited_chat_user)):
            return {"user_id": str(user.user_id)}

        chat_user = AuthenticatedUser(
            user_id=uuid4(),
            claims={"app_metadata": {"role": "user"}},
        )
        app.dependency_overrides[get_current_user] = lambda: chat_user
        app.state.rate_limiter = InMemoryRateLimiter()
        self.client = TestClient(app)

    def test_chat_limit_is_per_user_and_returns_429_with_retry_after(self):
        with patch.dict(os.environ, {"RATE_LIMIT_CHAT_PER_MINUTE": "2"}, clear=False):
            self.assertEqual(self.client.get("/chat-limited").status_code, 200)
            self.assertEqual(self.client.get("/chat-limited").status_code, 200)
            response = self.client.get("/chat-limited")
            self.assertEqual(response.status_code, 429)
            self.assertGreaterEqual(int(response.headers["Retry-After"]), 1)


class RateLimitFactoryTests(unittest.TestCase):
    def test_default_backend_is_process_local(self):
        with patch.dict(os.environ, {"RATE_LIMIT_BACKEND": "memory"}, clear=False):
            self.assertIsInstance(build_rate_limiter_from_env(), InMemoryRateLimiter)

    def test_redis_backend_requires_url(self):
        with patch.dict(
            os.environ,
            {"RATE_LIMIT_BACKEND": "redis", "REDIS_URL": ""},
            clear=False,
        ):
            with self.assertRaises(RuntimeError):
                build_rate_limiter_from_env()


if __name__ == "__main__":
    unittest.main()
