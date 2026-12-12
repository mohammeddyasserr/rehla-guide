import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, SecretStr


class APIKeyResponse(BaseModel):
    name: str


class _APIKey(BaseModel):
    name: str
    api_key: SecretStr


class APIKeysRotator:
    def __init__(self, prefix: str = "groq_api_") -> None:
        env_path = Path(__file__).resolve().parent.parent / ".env"
        load_dotenv(env_path)

        self.api_keys = [
            _APIKey(name=name, api_key=SecretStr(value))
            for name, value in os.environ.items()
            if name.lower().startswith(prefix.lower()) and value
        ]

        if not self.api_keys:
            raise ValueError(f"No API keys found with prefix '{prefix}'")

    def get_api(self) -> list[APIKeyResponse]:
        return [APIKeyResponse(name=api_key.name) for api_key in self.api_keys]


class GroqClientRotator:
    def __init__(self, api_keys: list[_APIKey]) -> None:
        self._clients = [
            (
                api_key.name,
                OpenAI(
                    api_key=api_key.api_key.get_secret_value(),
                    base_url="https://api.groq.com/openai/v1",
                    # A 429 is handled by the caller's grounded fallback. The
                    # SDK's own retry loop made one rate-limited turn wait for
                    # almost two minutes, so retries are disabled here.
                    max_retries=0,
                ),
            )
            for api_key in api_keys
        ]
        if not self._clients:
            raise ValueError("At least one Groq API key must be configured.")

        self._index = 0
        self._lock = threading.Lock()
        self._usage: ContextVar[list[str] | None] = ContextVar(
            f"groq_client_usage_{id(self)}",
            default=None,
        )

    def get_next_client(self) -> OpenAI:
        with self._lock:
            name, client = self._clients[self._index]
            self._index = (self._index + 1) % len(self._clients)
        usage = self._usage.get()
        if usage is not None:
            usage.append(name)
        return client

    @contextmanager
    def track_usage(self) -> Iterator[list[str]]:
        usage: list[str] = []
        token = self._usage.set(usage)
        try:
            yield usage
        finally:
            self._usage.reset(token)
