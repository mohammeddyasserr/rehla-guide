from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from pydantic import SecretStr

from agent.llm import ask
from services.api_keys_rotator import GroqClientRotator


class _FakeClient:
    def __init__(self, response):
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=response))]
            ))
        )


class GroqClientRotatorTests(TestCase):
    def test_llm_ask_selects_the_next_client_for_each_invocation(self):
        clients = [_FakeClient("first"), _FakeClient("second")]
        rotator = SimpleNamespace(
            clients=clients,
            index=0,
        )

        def get_next_client():
            client = rotator.clients[rotator.index]
            rotator.index = (rotator.index + 1) % len(rotator.clients)
            return client

        rotator.get_next_client = get_next_client

        responses = [
            ask("system", "user", groq_client=rotator, verbose=False)
            for _ in range(3)
        ]

        self.assertEqual(responses, ["first", "second", "first"])

    @patch("services.api_keys_rotator.OpenAI")
    def test_returns_clients_in_round_robin_order(self, openai_client):
        openai_client.side_effect = [object(), object(), object()]
        api_keys = [
            SimpleNamespace(name=f"groq_api_{index}", api_key=SecretStr("key"))
            for index in range(1, 4)
        ]

        rotator = GroqClientRotator(api_keys)
        clients = [rotator.get_next_client() for _ in range(7)]

        self.assertIs(clients[0], clients[3])
        self.assertIs(clients[1], clients[4])
        self.assertIs(clients[2], clients[5])
        self.assertIs(clients[0], clients[6])

    @patch("services.api_keys_rotator.OpenAI")
    def test_concurrent_selections_remain_evenly_rotated(self, openai_client):
        openai_client.side_effect = [object(), object(), object()]
        api_keys = [
            SimpleNamespace(name=f"groq_api_{index}", api_key=SecretStr("key"))
            for index in range(1, 4)
        ]
        rotator = GroqClientRotator(api_keys)

        with ThreadPoolExecutor(max_workers=12) as executor:
            clients = list(executor.map(lambda _: rotator.get_next_client(), range(120)))

        self.assertEqual(sorted(Counter(map(id, clients)).values()), [40, 40, 40])

    @patch("services.api_keys_rotator.OpenAI")
    def test_usage_tracking_reports_only_the_key_name(self, openai_client):
        openai_client.return_value = object()
        api_keys = [SimpleNamespace(name="groq_api_1", api_key=SecretStr("secret"))]
        rotator = GroqClientRotator(api_keys)

        with rotator.track_usage() as apis_used:
            rotator.get_next_client()

        self.assertEqual(apis_used, ["groq_api_1"])