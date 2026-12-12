"""Chat API: Supabase authentication, `user` role, and per-user ownership.

Tokens are minted locally and verified by the real `SupabaseTokenVerifier`
(shared-secret HS256, plus an ES256 key served by a fake JWKS client), so the
full auth path runs without calling Supabase.
"""

import os
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import UUID, uuid4

os.environ.setdefault("DATABASE_URL", "sqlite://")

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import get_db
from models.chat import ChatMessage, ChatThread
from routes.chats import router
from services import auth
from services.auth import SupabaseTokenVerifier

PROJECT_URL = "https://test-project.supabase.co"
ISSUER = f"{PROJECT_URL}/auth/v1"
SECRET = "test-shared-secret-at-least-32-bytes-long!"
USER_A = UUID("11111111-1111-1111-1111-111111111111")
USER_B = UUID("22222222-2222-2222-2222-222222222222")


def make_token(
    user_id=USER_A,
    app_role="user",
    *,
    secret=SECRET,
    algorithm="HS256",
    headers=None,
    **overrides,
):
    now = int(time.time())
    claims = {
        "sub": str(user_id),
        "aud": "authenticated",
        "iss": ISSUER,
        "iat": now,
        "exp": now + 3600,
        "role": "authenticated",
        "app_metadata": {"provider": "email", **({"role": app_role} if app_role else {})},
        "user_metadata": {},
    }
    claims.update(overrides)
    claims = {key: value for key, value in claims.items() if value is not None}
    return jwt.encode(claims, secret, algorithm=algorithm, headers=headers)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


class FakeChatGraph:
    def __init__(self):
        self.configs = []
        self.calls = 0
        self.failures_remaining = 0
        self.response_text = "What is your preferred travel date?"

    def invoke(self, graph_input, config):
        self.calls += 1
        self.configs.append(config)
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise RuntimeError("simulated graph failure")
        return {
            "response": self.response_text,
            "requires_user_input": True,
            "trip_plan": None,
        }


class FakeGroqClientRotator:
    @contextmanager
    def track_usage(self):
        yield ["groq_api_1"]


class ChatApiTestCase(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        ChatThread.__table__.create(engine)
        ChatMessage.__table__.create(engine)
        session_factory = sessionmaker(bind=engine, expire_on_commit=False)
        self.db_session = session_factory()
        self.addCleanup(engine.dispose)
        self.addCleanup(self.db_session.close)

        self.es256_key = ec.generate_private_key(ec.SECP256R1())
        public_key = self.es256_key.public_key()

        class FakeJwksClient:
            def get_signing_key_from_jwt(self, token):
                if jwt.get_unverified_header(token).get("kid") != "test-key":
                    raise jwt.PyJWKClientError("Unable to find a signing key")
                return type("SigningKey", (), {"key": public_key})()

        verifier = SupabaseTokenVerifier(PROJECT_URL, jwt_secret=SECRET, jwks_client=FakeJwksClient())
        verifier_patch = patch.object(auth, "get_token_verifier", return_value=verifier)
        verifier_patch.start()
        self.addCleanup(verifier_patch.stop)

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.db_session
        self.graph = FakeChatGraph()
        app.state.chat_graph = self.graph
        app.state.groq_client_rotator = FakeGroqClientRotator()
        self.client = TestClient(app)

    def post_chat(self, message, chat_id=None, token=None):
        token = token or make_token()
        body = {"message": message, **({"chat_id": str(chat_id)} if chat_id else {})}
        return self.client.post("/chats", json=body, headers=bearer(token))

    def add_thread(self, owner_id, updated_at, messages=()):
        thread = ChatThread(thread_id=uuid4(), owner_id=owner_id, created_at=updated_at, updated_at=updated_at)
        self.db_session.add(thread)
        for offset, (role, content) in enumerate(messages):
            self.db_session.add(
                ChatMessage(
                    thread_id=thread.thread_id,
                    role=role,
                    content=content,
                    created_at=updated_at + timedelta(seconds=offset),
                )
            )
        self.db_session.commit()
        return thread


class ChatOwnershipTests(ChatApiTestCase):
    def test_new_thread_is_owned_by_authenticated_user(self):
        response = self.post_chat("Plan a trip to Cairo")

        self.assertEqual(response.status_code, 200, response.text)
        chat_id = UUID(response.json()["chat_id"])
        thread = self.db_session.get(ChatThread, chat_id)
        self.assertEqual(thread.owner_id, USER_A)
        self.assertEqual(response.json()["apis_used"], ["groq_api_1"])

    def test_client_cannot_choose_owner_or_new_chat_id(self):
        # Extra fields such as a user id are ignored; a new chat always gets a server id.
        response = self.client.post(
            "/chats",
            json={"message": "hi", "user_id": str(USER_B), "owner_id": str(USER_B)},
            headers=bearer(make_token()),
        )
        thread = self.db_session.get(ChatThread, UUID(response.json()["chat_id"]))
        self.assertEqual(thread.owner_id, USER_A)

    def test_each_new_chat_starts_with_a_fresh_thread(self):
        first = self.post_chat("Plan a trip to Cairo").json()
        second = self.post_chat("Tell me about Luxor").json()

        self.assertNotEqual(first["chat_id"], second["chat_id"])
        # Each new chat must run under its own checkpoint thread; otherwise
        # LangGraph would replay the previous chat's state into the new one.
        self.assertEqual(
            [config["configurable"]["thread_id"] for config in self.graph.configs],
            [first["chat_id"], second["chat_id"]],
        )
        first_messages = self.client.get(
            f"/chats/{first['chat_id']}/messages", headers=bearer(make_token())
        ).json()
        second_messages = self.client.get(
            f"/chats/{second['chat_id']}/messages", headers=bearer(make_token())
        ).json()
        self.assertEqual(
            [message["content"] for message in first_messages],
            ["Plan a trip to Cairo", "What is your preferred travel date?"],
        )
        self.assertEqual(
            [message["content"] for message in second_messages],
            ["Tell me about Luxor", "What is your preferred travel date?"],
        )

    def test_user_can_continue_own_thread(self):
        first = self.post_chat("Plan a trip to Cairo").json()
        second = self.post_chat("Five days", chat_id=first["chat_id"])

        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["chat_id"], first["chat_id"])
        self.assertEqual(
            [config["configurable"]["thread_id"] for config in self.graph.configs],
            [first["chat_id"], first["chat_id"]],
        )
        messages = self.client.get(f"/chats/{first['chat_id']}/messages", headers=bearer(make_token())).json()
        self.assertEqual(
            [(message["role"], message["content"]) for message in messages],
            [
                ("user", "Plan a trip to Cairo"),
                ("assistant", "What is your preferred travel date?"),
                ("user", "Five days"),
                ("assistant", "What is your preferred travel date?"),
            ],
        )

    def test_user_cannot_continue_another_users_thread(self):
        chat_id = self.post_chat("Plan a trip to Cairo").json()["chat_id"]
        self.graph.configs.clear()

        response = self.post_chat("hijack", chat_id=chat_id, token=make_token(USER_B))

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.graph.configs, [])  # graph never invoked
        contents = [m.content for m in self.db_session.query(ChatMessage).filter_by(thread_id=UUID(chat_id))]
        self.assertNotIn("hijack", contents)

    def test_nonexistent_and_legacy_threads_are_not_found(self):
        legacy = self.add_thread(None, datetime(2026, 1, 1, tzinfo=timezone.utc), [("user", "old")])
        for chat_id in (uuid4(), legacy.thread_id):
            with self.subTest(chat_id=chat_id):
                self.assertEqual(self.post_chat("hello", chat_id=chat_id).status_code, 404)
                self.assertEqual(
                    self.client.get(f"/chats/{chat_id}/messages", headers=bearer(make_token())).status_code,
                    404,
                )
        self.assertEqual(self.graph.configs, [])
        # The legacy thread is preserved, not deleted or reassigned.
        self.assertIsNone(self.db_session.get(ChatThread, legacy.thread_id).owner_id)

    def test_listing_returns_only_own_chats_newest_first(self):
        base = datetime(2026, 11, 1, tzinfo=timezone.utc)
        older = self.add_thread(USER_A, base, [("user", "first"), ("assistant", "reply one")])
        newer = self.add_thread(USER_A, base + timedelta(days=1), [("user", "x" * 500)])
        empty = self.add_thread(USER_A, base - timedelta(days=1))
        self.add_thread(USER_B, base + timedelta(days=2), [("user", "B's secret")])
        self.add_thread(None, base + timedelta(days=3), [("user", "legacy")])

        response = self.client.get("/chats", headers=bearer(make_token()))

        self.assertEqual(response.status_code, 200, response.text)
        chats = response.json()
        self.assertEqual(
            [chat["chat_id"] for chat in chats],
            [str(newer.thread_id), str(older.thread_id), str(empty.thread_id)],
        )
        self.assertEqual(chats[0]["last_message_preview"], "x" * 200)
        self.assertEqual(chats[1]["last_message_role"], "assistant")
        self.assertEqual(chats[1]["last_message_preview"], "reply one")
        self.assertIsNone(chats[2]["last_message_preview"])
        self.assertEqual(
            set(chats[0]),
            {"chat_id", "title", "created_at", "updated_at", "last_message_role", "last_message_preview"},
        )

        limited = self.client.get("/chats?limit=1", headers=bearer(make_token())).json()
        self.assertEqual([chat["chat_id"] for chat in limited], [str(newer.thread_id)])
        next_page = self.client.get("/chats?limit=1&offset=1", headers=bearer(make_token())).json()
        self.assertEqual([chat["chat_id"] for chat in next_page], [str(older.thread_id)])
        for bad in ("0", "101"):
            self.assertEqual(self.client.get(f"/chats?limit={bad}", headers=bearer(make_token())).status_code, 422)
        self.assertEqual(self.client.get("/chats?offset=-1", headers=bearer(make_token())).status_code, 422)

    def test_user_cannot_list_another_users_chats(self):
        base = datetime(2026, 11, 1, tzinfo=timezone.utc)
        self.add_thread(USER_A, base, [("user", "A private chat")])
        self.add_thread(USER_B, base, [("user", "B private chat")])

        response = self.client.get(
            f"/chats?user_id={USER_B}",
            headers=bearer(make_token(user_id=USER_A)),
        )

        self.assertEqual(response.status_code, 403)

    def test_admin_can_list_chats_for_selected_user(self):
        base = datetime(2026, 11, 1, tzinfo=timezone.utc)
        thread_a = self.add_thread(USER_A, base, [("user", "A private chat")])
        thread_b = self.add_thread(USER_B, base, [("user", "B private chat")])

        response = self.client.get(
            f"/chats?user_id={USER_B}",
            headers=bearer(make_token(user_id=USER_A, app_role="admin")),
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([chat["chat_id"] for chat in response.json()], [str(thread_b.thread_id)])
        self.assertNotEqual(response.json()[0]["chat_id"], str(thread_a.thread_id))

    def test_messages_only_for_owner_with_ordering_and_limit(self):
        base = datetime(2026, 11, 1, tzinfo=timezone.utc)
        thread = self.add_thread(
            USER_A, base, [("user", "m1"), ("assistant", "m2"), ("user", "m3"), ("assistant", "m4")]
        )

        own = self.client.get(f"/chats/{thread.thread_id}/messages", headers=bearer(make_token()))
        self.assertEqual([m["content"] for m in own.json()], ["m1", "m2", "m3", "m4"])
        # Limit keeps the most recent messages, still in chronological order.
        latest_two = self.client.get(f"/chats/{thread.thread_id}/messages?limit=2", headers=bearer(make_token()))
        self.assertEqual([m["content"] for m in latest_two.json()], ["m3", "m4"])
        for bad in ("0", "501"):
            self.assertEqual(
                self.client.get(f"/chats/{thread.thread_id}/messages?limit={bad}", headers=bearer(make_token())).status_code,
                422,
            )

        other = self.client.get(f"/chats/{thread.thread_id}/messages", headers=bearer(make_token(USER_B)))
        self.assertEqual(other.status_code, 404)


class ChatIdempotencyTests(ChatApiTestCase):
    def messages_for(self, chat_id):
        response = self.client.get(
            f"/chats/{chat_id}/messages", headers=bearer(make_token())
        )
        self.assertEqual(response.status_code, 200, response.text)
        return [(message["role"], message["content"]) for message in response.json()]

    def test_failed_new_chat_retry_reuses_the_orphan_thread(self):
        self.graph.failures_remaining = 1

        failed = self.post_chat("Plan a trip to Cairo")
        self.assertEqual(failed.status_code, 502)
        chat_id = UUID(failed.headers["x-chat-id"])
        # The user turn is preserved so the retry can continue it.
        self.assertEqual(
            self.messages_for(chat_id),
            [("user", "Plan a trip to Cairo")],
        )

        retry = self.post_chat("Plan a trip to Cairo")
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["chat_id"], str(chat_id))
        self.assertEqual(
            self.messages_for(chat_id),
            [
                ("user", "Plan a trip to Cairo"),
                ("assistant", "What is your preferred travel date?"),
            ],
        )
        # The retry reused the failed thread instead of creating a second one.
        threads = (
            self.db_session.query(ChatThread).filter_by(owner_id=USER_A).all()
        )
        self.assertEqual(len(threads), 1)

    def test_failed_existing_chat_retry_does_not_duplicate_the_user_turn(self):
        first = self.post_chat("Plan a trip to Cairo")
        chat_id = first.json()["chat_id"]
        self.graph.failures_remaining = 1

        failed = self.post_chat("Five days", chat_id=chat_id)
        self.assertEqual(failed.status_code, 502)
        self.assertEqual(
            self.messages_for(chat_id),
            [
                ("user", "Plan a trip to Cairo"),
                ("assistant", "What is your preferred travel date?"),
                ("user", "Five days"),
            ],
        )

        retry = self.post_chat("Five days", chat_id=chat_id)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(
            self.messages_for(chat_id),
            [
                ("user", "Plan a trip to Cairo"),
                ("assistant", "What is your preferred travel date?"),
                ("user", "Five days"),
                ("assistant", "What is your preferred travel date?"),
            ],
        )

    def test_completed_turn_retry_returns_stored_answer_without_duplicating(self):
        first = self.post_chat("Plan a trip to Cairo")
        chat_id = first.json()["chat_id"]
        calls_before = self.graph.calls

        self.graph.response_text = "A second, different answer"
        retry = self.post_chat("Plan a trip to Cairo", chat_id=chat_id)

        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["message"], "What is your preferred travel date?")
        self.assertEqual(self.graph.calls, calls_before)  # graph was not re-run
        self.assertEqual(
            self.messages_for(chat_id),
            [
                ("user", "Plan a trip to Cairo"),
                ("assistant", "What is your preferred travel date?"),
            ],
        )

    def test_failed_new_chat_can_be_retried_with_the_returned_chat_id(self):
        self.graph.failures_remaining = 1

        failed = self.post_chat("hello")
        self.assertEqual(failed.status_code, 502)
        chat_id = failed.headers["x-chat-id"]

        retry = self.post_chat("hello", chat_id=chat_id)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(
            self.messages_for(UUID(chat_id)),
            [
                ("user", "hello"),
                ("assistant", "What is your preferred travel date?"),
            ],
        )

    def test_failure_before_persistence_leaves_history_unchanged(self):
        chat_id = self.post_chat("Plan a trip to Cairo").json()["chat_id"]
        before = self.messages_for(chat_id)

        response = self.post_chat(
            "hijack", chat_id=chat_id, token=make_token(USER_B)
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.messages_for(chat_id), before)


class ChatAuthorizationTests(ChatApiTestCase):
    def endpoints(self, token_headers):
        thread = self.add_thread(USER_A, datetime(2026, 11, 1, tzinfo=timezone.utc))
        return [
            self.client.post("/chats", json={"message": "hi"}, headers=token_headers),
            self.client.post("/chats", json={"message": "hi", "chat_id": str(thread.thread_id)}, headers=token_headers),
            self.client.get("/chats", headers=token_headers),
            self.client.get(f"/chats/{thread.thread_id}/messages", headers=token_headers),
        ]

    def test_missing_or_invalid_authentication_is_401(self):
        now = int(time.time())
        cases = {
            "no header": {},
            "not bearer": {"Authorization": f"Basic {make_token()}"},
            "garbage": bearer("not-a-jwt"),
            "wrong secret": bearer(make_token(secret="another-secret-that-is-32-bytes-long")),
            "expired": bearer(make_token(exp=now - 3600, iat=now - 7200)),
            "wrong issuer": bearer(make_token(iss="https://evil.supabase.co/auth/v1")),
            "wrong audience": bearer(make_token(aud="anon")),
            "anon key token": bearer(make_token(role="anon")),
            "no subject": bearer(make_token(sub=None)),
            "alg none": bearer(jwt.encode({"sub": str(USER_A)}, None, algorithm="none")),
            "unknown jwks key": bearer(
                make_token(secret=self.es256_key, algorithm="ES256", headers={"kid": "other"})
            ),
        }
        for name, headers in cases.items():
            with self.subTest(name):
                for response in self.endpoints(headers):
                    self.assertEqual(response.status_code, 401, (name, response.text))
                    self.assertEqual(response.headers.get("www-authenticate"), "Bearer")
        self.assertEqual(self.graph.configs, [])

    def test_hs256_rejected_when_no_shared_secret_configured(self):
        verifier = SupabaseTokenVerifier(PROJECT_URL, jwt_secret=None, jwks_client=object())
        with patch.object(auth, "get_token_verifier", return_value=verifier):
            response = self.client.get("/chats", headers=bearer(make_token()))
        self.assertEqual(response.status_code, 401)

    def test_asymmetric_jwks_token_is_accepted(self):
        token = make_token(secret=self.es256_key, algorithm="ES256", headers={"kid": "test-key"})
        self.assertEqual(self.client.get("/chats", headers=bearer(token)).status_code, 200)

    def test_valid_token_without_user_role_is_403(self):
        cases = {
            "no app role": make_token(app_role=None),
            "other app role": make_token(app_role="admin"),
            "case mismatch": make_token(app_role="User"),
            # Untrusted / unrelated sources of "user" must not grant access.
            "user_metadata role": make_token(app_role=None, user_metadata={"role": "user"}),
            "top-level role claim": make_token(app_role=None, role="authenticated"),
        }
        for name, token in cases.items():
            with self.subTest(name):
                for response in self.endpoints(bearer(token)):
                    self.assertEqual(response.status_code, 403, (name, response.text))
        self.assertEqual(self.graph.configs, [])

    def test_request_cannot_supply_its_own_role(self):
        token = make_token(app_role=None)
        response = self.client.post(
            "/chats?role=user",
            json={"message": "hi", "role": "user", "app_metadata": {"role": "user"}},
            headers={**bearer(token), "X-User-Role": "user"},
        )
        self.assertEqual(response.status_code, 403)


class TokenVerifierConfigTests(unittest.TestCase):
    def test_project_url_must_not_be_a_database_url(self):
        with self.assertRaises(RuntimeError):
            SupabaseTokenVerifier("postgresql://user:pass@db.example.co:5432/postgres", jwks_client=object())

    def test_missing_project_url_fails_fast(self):
        auth.get_token_verifier.cache_clear()
        self.addCleanup(auth.get_token_verifier.cache_clear)
        with patch.dict(os.environ, {"SUPABASE_URL": ""}):
            with self.assertRaises(RuntimeError):
                auth.get_token_verifier()


if __name__ == "__main__":
    unittest.main()


def test_localize_plan_payloads_arabic_warnings():
    from routes.chats import _localize_plan_payloads

    trip_plan = {
        "warnings": [
            "Road routing was unavailable; travel times are straight-line "
            "estimates, not exact road durations."
        ],
        "days": [
            {
                "warnings": [],
                "stops": [
                    {
                        "place_name": "المتحف المصري بالتحرير",
                        "warnings": [
                            "Egyptian Museum in Tahrir: opening hours are unknown; "
                            "the visit was not assumed to be closed."
                        ],
                    }
                ],
            }
        ],
    }
    budget = {
        "budget_warnings": [
            "Egyptian Museum in Tahrir: no foreigner child price is available; "
            "no child cost was invented."
        ],
        "included_places": [
            {
                "place_name": "Egyptian Museum in Tahrir",
                "place_name_ar": "المتحف المصري بالتحرير",
            }
        ],
    }

    plan_ar, budget_ar = _localize_plan_payloads(trip_plan, budget, "ar")
    assert plan_ar["days"][0]["stops"][0]["warnings"][0].startswith(
        "المتحف المصري بالتحرير: ساعات العمل غير معروفة"
    )
    assert "no foreigner child price" not in budget_ar["budget_warnings"][0]
    assert "توجيه الطرق غير متاح" in plan_ar["warnings"][0]

    plan_en, budget_en = _localize_plan_payloads(trip_plan, budget, "en")
    assert plan_en is trip_plan and budget_en is budget
