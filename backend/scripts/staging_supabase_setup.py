"""Create staging-only Supabase Storage bucket and QA users.

Refuses the known production project ref. Writes the generated QA passwords to
a git-ignored local file and never prints them to the console.

    python -m scripts.staging_supabase_setup check
    python -m scripts.staging_supabase_setup bucket
    python -m scripts.staging_supabase_setup users
    python -m scripts.staging_supabase_setup all
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND_ROOT / ".env")

PRODUCTION_PROJECT_REFS = {"tzingnrcxunecrcdymrk"}
BUCKET_ID = "place-documents"
CREDENTIALS_FILE = BACKEND_ROOT.parent / "rehla-test-credentials.local.md"

ADMIN_EMAIL = "qa.admin@rehla.test"
USER_EMAIL = "qa.user@rehla.test"


class UnsafeProject(RuntimeError):
    pass


def _supabase_url() -> str:
    url = (os.getenv("SUPABASE_URL") or "").rstrip("/")
    if not url:
        raise UnsafeProject("SUPABASE_URL is not set.")
    host = urlsplit(url).hostname or ""
    if host.split(".")[0] in PRODUCTION_PROJECT_REFS:
        raise UnsafeProject("SUPABASE_URL points to the known production project.")
    return url


def _service_key() -> str:
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not key:
        raise UnsafeProject("SUPABASE_SERVICE_ROLE_KEY is not set.")
    return key


def _request(method: str, path: str, body: dict | None = None) -> tuple[int, dict | list | None]:
    url = _supabase_url() + path
    key = _service_key()
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"message": raw}
        return exc.code, payload


def ensure_bucket() -> None:
    status, payload = _request("GET", f"/storage/v1/bucket/{BUCKET_ID}")
    if status == 200:
        print("BUCKET_PRESENT", BUCKET_ID)
    else:
        status, payload = _request(
            "POST",
            "/storage/v1/bucket",
            {"id": BUCKET_ID, "name": BUCKET_ID, "public": True},
        )
        if status not in (200, 201):
            raise RuntimeError(f"Bucket creation failed: HTTP {status} {payload}")
        print("BUCKET_CREATED", BUCKET_ID)


def _list_users() -> list[dict]:
    status, payload = _request("GET", "/auth/v1/admin/users?page=1&per_page=200")
    if status != 200 or not isinstance(payload, dict):
        raise RuntimeError(f"User listing failed: HTTP {status} {payload}")
    return list(payload.get("users") or [])


def _upsert_user(email: str, role: str, name: str, password: str) -> None:
    users = _list_users()
    existing = next((u for u in users if str(u.get("email", "")).lower() == email.lower()), None)
    if existing:
        user_id = existing["id"]
        status, payload = _request(
            "PUT",
            f"/auth/v1/admin/users/{user_id}",
            {
                "password": password,
                "email_confirm": True,
                "app_metadata": {"role": role, "name": name},
                "user_metadata": {"name": name},
            },
        )
        if status != 200:
            raise RuntimeError(f"Updating {email} failed: HTTP {status} {payload}")
        print("USER_UPDATED", email, "role=" + role)
        return

    status, payload = _request(
        "POST",
        "/auth/v1/admin/users",
        {
            "email": email,
            "password": password,
            "email_confirm": True,
            "app_metadata": {"role": role, "name": name},
            "user_metadata": {"name": name},
        },
    )
    if status not in (200, 201):
        raise RuntimeError(f"Creating {email} failed: HTTP {status} {payload}")
    print("USER_CREATED", email, "role=" + role)


def create_users() -> None:
    admin_password = secrets.token_urlsafe(18)
    user_password = secrets.token_urlsafe(18)
    _upsert_user(ADMIN_EMAIL, "admin", "Rehla QA Admin", admin_password)
    _upsert_user(USER_EMAIL, "user", "Rehla QA User", user_password)

    CREDENTIALS_FILE.write_text(
        "\n".join(
            [
                "# Rehla staging QA logins (git-ignored; do not commit)",
                "",
                "Frontend: http://localhost:5173",
                "API: http://localhost:8000",
                f"Admin: {ADMIN_EMAIL} / {admin_password}",
                f"User: {USER_EMAIL} / {user_password}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print("CREDENTIALS_FILE", CREDENTIALS_FILE)
    print("ADMIN_EMAIL", ADMIN_EMAIL)
    print("USER_EMAIL", USER_EMAIL)


def check() -> None:
    status, _ = _request("GET", f"/storage/v1/bucket/{BUCKET_ID}")
    print("BUCKET", "PRESENT" if status == 200 else f"MISSING (HTTP {status})")
    users = _list_users()
    emails = {str(u.get("email", "")).lower() for u in users}
    for email in (ADMIN_EMAIL, USER_EMAIL):
        print("USER", email, "PRESENT" if email.lower() in emails else "MISSING")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("check", "bucket", "users", "all"))
    args = parser.parse_args()
    try:
        _supabase_url()  # validate before any action
        if args.command == "check":
            check()
        elif args.command == "bucket":
            ensure_bucket()
        elif args.command == "users":
            create_users()
        else:
            ensure_bucket()
            create_users()
        return 0
    except UnsafeProject as exc:
        print("REFUSED:", exc)
        return 3
    except Exception as exc:
        print("ERROR:", type(exc).__name__, str(exc)[:300])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
