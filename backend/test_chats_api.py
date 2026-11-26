import os
from contextlib import contextmanager
from uuid import UUID

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request
import unittest

from models.chat import ChatMessage, ChatThread
from routes.chats import ChatRequest, get_chat_messages, send_message


class FakeChatGraph:
    def __init__(self):
        self.configs = []

    def invoke(self, graph_input, config):
        self.configs.append(config)
        return {
            "response": "What is your preferred travel date?",
            "requires_user_input": True,
            "trip_plan": None,
        }


class FakeGroqClientRotator:
    @contextmanager
    def track_usage(self):
        yield ["groq_api_1"]


class ChatApiTests(unittest.TestCase):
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

    def test_chat_endpoint_persists_turns_and_resumes_same_thread(self):
        app = FastAPI()
        graph = FakeChatGraph()
        app.state.chat_graph = graph
        app.state.groq_client_rotator = FakeGroqClientRotator()
        request = Request({"type": "http", "app": app})

        first = send_message(
            ChatRequest(message="Plan a trip to Cairo"),
            request,
            self.db_session,
        )
        second = send_message(
            ChatRequest(message="Five days", chat_id=first.chat_id),
            request,
            self.db_session,
        )

        self.assertIsInstance(first.chat_id, UUID)
        self.assertEqual(second.chat_id, first.chat_id)
        self.assertEqual(first.apis_used, ["groq_api_1"])
        self.assertEqual(second.apis_used, ["groq_api_1"])
        self.assertEqual(
            [call["configurable"]["thread_id"] for call in graph.configs],
            [str(first.chat_id), str(first.chat_id)],
        )

        messages = get_chat_messages(first.chat_id, self.db_session, limit=100)
        self.assertEqual(
            [(message.role, message.content) for message in messages],
            [
                ("user", "Plan a trip to Cairo"),
                ("assistant", "What is your preferred travel date?"),
                ("user", "Five days"),
                ("assistant", "What is your preferred travel date?"),
            ],
        )