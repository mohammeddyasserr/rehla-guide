import os
from pathlib import Path

from dotenv import load_dotenv


class APIKeysRotator:
    def __init__(self, prefix: str = "groq_api_") -> None:
        env_path = Path(__file__).resolve().parent.parent / ".env"
        load_dotenv(env_path)

        self.api_keys = [
            value
            for name, value in os.environ.items()
            if name.lower().startswith(prefix.lower()) and value
        ]

        if not self.api_keys:
            raise ValueError(f"No API keys found with prefix '{prefix}'")

    def get_api(self) -> list[str]:
        if len(self.api_keys) > 1:
            self.api_keys.insert(0, self.api_keys.pop())

        return self.api_keys.copy()
