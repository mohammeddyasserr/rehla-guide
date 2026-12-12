import os
from pathlib import Path

from dotenv import load_dotenv

# ``main`` imports settings before ``database`` (which also loads .env), so
# load the backend .env here as well; otherwise CORS/debug settings from .env
# would be silently ignored.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def parse_cors_origins(raw: str) -> list[str]:
    """Parse a comma-separated origin list and reject credentials-unsafe wildcards.

    The API always enables credentialed CORS (the browser sends the bearer
    token), and ``Access-Control-Allow-Origin: *`` must never be combined with
    credentials. Failing fast here prevents an operator from silently opening
    the API to every origin with ``CORS_ORIGINS=*``.
    """
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError(
            "CORS_ORIGINS must list explicit origins when credentials are enabled; "
            "'*' is not allowed."
        )
    return origins


class Settings:
    app_name: str = "Rehla Guide"
    cors_origins: list[str] = parse_cors_origins(
        os.getenv("CORS_ORIGINS", "http://localhost:5173")
    )


settings = Settings()
