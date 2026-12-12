"""Staging-only PostgreSQL bootstrap / migration runner.

This project has no migration framework, so this script applies the reviewed
SQL files in order. It is intentionally hard to point at production:

* writes require ``REHLA_STAGING_CONFIRMED=1``;
* the known production project ref is refused outright;
* ``DATABASE_URL`` and ``REHLA_STAGING_DATABASE_URL`` must resolve to the same
  non-production project before any write;
* the sanitized target (host/db/project ref, never the password) is printed
  before every write.

Commands
--------
    python -m scripts.staging_admin audit      # read-only target inspection
    python -m scripts.staging_admin bootstrap  # create base tables (empty DB)
    python -m scripts.staging_admin migrate    # 000 preflight + 001 + 002 + 003
    python -m scripts.staging_admin verify     # read-only post-migration checks
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

load_dotenv(BACKEND_ROOT / ".env")

MIGRATIONS = BACKEND_ROOT / "migrations"
PRODUCTION_PROJECT_REFS = {"tzingnrcxunecrcdymrk"}


class UnsafeTarget(RuntimeError):
    pass


def _parse(url: str) -> dict[str, str]:
    parsed = urlsplit(url.replace("postgres://", "postgresql://", 1))
    username = unquote(parsed.username or "")
    project_ref = username.split(".", 1)[1] if username.startswith("postgres.") else ""
    return {
        "scheme": parsed.scheme,
        "host": parsed.hostname or "",
        "port": str(parsed.port or ""),
        "database": (parsed.path or "/").lstrip("/"),
        "project_ref": project_ref,
    }


def _summary(url: str) -> str:
    info = _parse(url)
    return (
        f"{info['scheme']}://postgres.{info['project_ref']}"
        f"@{info['host']}:{info['port']}/{info['database']}"
    )


def _assert_staging(write: bool) -> tuple[str, dict[str, str]]:
    app_url = os.getenv("DATABASE_URL", "")
    staging_url = os.getenv("REHLA_STAGING_DATABASE_URL", "")

    if write:
        if not app_url or not staging_url:
            raise UnsafeTarget(
                "Both DATABASE_URL and REHLA_STAGING_DATABASE_URL must be set "
                "to the staging project before any write."
            )
        if os.getenv("REHLA_STAGING_CONFIRMED") != "1":
            raise UnsafeTarget("REHLA_STAGING_CONFIRMED must be exactly 1.")
        app_info, staging_info = _parse(app_url), _parse(staging_url)
        if app_info["project_ref"] != staging_info["project_ref"]:
            raise UnsafeTarget(
                "DATABASE_URL and REHLA_STAGING_DATABASE_URL point to different "
                "projects. Refusing to write."
            )
        if app_info["project_ref"] in PRODUCTION_PROJECT_REFS:
            raise UnsafeTarget("Refusing to write to the known production project.")
        expected_host = os.getenv("REHLA_STAGING_EXPECTED_HOST")
        expected_db = os.getenv("REHLA_STAGING_EXPECTED_DATABASE")
        if expected_host and staging_info["host"] != expected_host:
            raise UnsafeTarget("Staging host does not match REHLA_STAGING_EXPECTED_HOST.")
        if expected_db and staging_info["database"] != expected_db:
            raise UnsafeTarget(
                "Staging database does not match REHLA_STAGING_EXPECTED_DATABASE."
            )
        return staging_url, staging_info

    url = staging_url or app_url
    if not url:
        raise UnsafeTarget("Neither REHLA_STAGING_DATABASE_URL nor DATABASE_URL is set.")
    return url, _parse(url)


def _strip_psql_meta(sql: str) -> str:
    return "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("\\")
    )


def _run_file(engine, path: Path, *, strip_psql_meta: bool = False) -> None:
    sql = path.read_text(encoding="utf-8")
    if strip_psql_meta:
        sql = _strip_psql_meta(sql)
    raw = engine.raw_connection()
    try:
        raw.autocommit = True
        with raw.cursor() as cursor:
            cursor.execute(sql)
            for notice in getattr(raw, "notices", []) or []:
                print("NOTICE", str(notice).strip())
    finally:
        raw.close()


def _audit(engine) -> None:
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        print(
            "SERVER",
            conn.execute(text("select version()")).scalar(),
        )
        for table in (
            "places",
            "chat_threads",
            "chat_messages",
            "ingestion_batches",
            "ingestion_items",
            "checkpoints",
            "checkpoint_blobs",
            "checkpoint_writes",
        ):
            present = conn.execute(
                text("select to_regclass('public.' || :t)"), {"t": table}
            ).scalar()
            print("TABLE", table, "PRESENT" if present else "ABSENT")
        columns = conn.execute(
            text(
                "select column_name from information_schema.columns "
                "where table_schema='public' and table_name='places' "
                "order by ordinal_position"
            )
        ).scalars().all()
        print("PLACES_COLUMNS", columns)
        for table in ("places", "chat_threads", "chat_messages"):
            try:
                count = conn.execute(text(f"select count(*) from public.{table}")).scalar()
                print("COUNT", table, count)
            except Exception as exc:  # table may not exist yet
                print("COUNT", table, "ERR", type(exc).__name__)


def _verify(engine) -> None:
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        count = conn.execute(text("select count(*) from public.places")).scalar()
        missing = conn.execute(
            text("select count(*) from public.places where external_id is null")
        ).scalar()
        duplicates = conn.execute(
            text(
                "select count(*) from (select external_id from public.places "
                "where external_id is not null group by external_id "
                "having count(*) > 1) d"
            )
        ).scalar()
        print("PLACES", count, "MISSING_EXTERNAL_ID", missing, "DUPLICATE_GROUPS", duplicates)
        same = conn.execute(
            text(
                "select count(*) from public.places p "
                "join public.places q on p.external_id = q.external_id "
                "and p.id <> q.id"
            )
        ).scalar()
        print("EXTERNAL_ID_JOIN_DUPLICATES", same)
        print("SAMPLE_ROWS")
        rows = conn.execute(
            text(
                "select external_id, name, name_ar, city from public.places "
                "order by city, name limit 5"
            )
        ).all()
        for row in rows:
            print("ROW", row[0], "|", row[1], "|", row[2], "|", row[3])
        for table in ("ingestion_batches", "ingestion_items"):
            present = conn.execute(
                text("select to_regclass('public.' || :t)"), {"t": table}
            ).scalar()
            print("TABLE", table, "PRESENT" if present else "ABSENT")
        columns = conn.execute(
            text(
                "select column_name from information_schema.columns "
                "where table_schema='public' and table_name='places' "
                "order by ordinal_position"
            )
        ).scalars().all()
        print("PLACES_COLUMNS", columns)
        for constraint in ("ck_places_price_status", "ck_places_hours_status"):
            present = conn.execute(
                text(
                    "select count(*) from pg_constraint where conname=:c "
                    "and conrelid='public.places'::regclass"
                ),
                {"c": constraint},
            ).scalar()
            print("CONSTRAINT", constraint, "PRESENT" if present else "ABSENT")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command", choices=("audit", "bootstrap", "migrate", "verify")
    )
    args = parser.parse_args()

    try:
        if args.command == "audit":
            url, info = _assert_staging(write=False)
            print("TARGET", _summary(url), "(read-only)")
            _audit(create_engine(url))
            return 0

        if args.command == "verify":
            url, info = _assert_staging(write=False)
            print("TARGET", _summary(url), "(read-only)")
            _verify(create_engine(url))
            return 0

        url, info = _assert_staging(write=True)
        print("TARGET", _summary(url))
        engine = create_engine(url)

        if args.command == "bootstrap":
            print("APPLY staging_base_schema.sql")
            _run_file(engine, MIGRATIONS / "staging_base_schema.sql")
            _audit(engine)
            return 0

        if args.command == "migrate":
            print("APPLY 000_preflight_checks.sql (read-only)")
            _run_file(engine, MIGRATIONS / "000_preflight_checks.sql", strip_psql_meta=True)
            for name in (
                "001_chat_thread_owner.sql",
                "002_places_normalization.sql",
                "003_continuous_ingestion.sql",
            ):
                print("APPLY", name)
                _run_file(engine, MIGRATIONS / name)
            _verify(engine)
            return 0
    except UnsafeTarget as exc:
        print("REFUSED:", exc)
        return 3

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
