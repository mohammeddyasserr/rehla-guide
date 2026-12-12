"""Resolve the dedicated staging database target for importer apply mode.

The importer must never write to ``DATABASE_URL`` implicitly. Apply mode is
therefore gated behind three independent controls:

* ``REHLA_STAGING_DATABASE_URL`` must be set explicitly;
* ``REHLA_STAGING_CONFIRMED`` must be exactly ``1``;
* the staging target must not resolve to the same host/port/database as
  ``DATABASE_URL``; different credentials do not make it a separate database.

Optional identity assertions let an operator pin the expected server and
database before any connection is made::

    REHLA_STAGING_EXPECTED_HOST=staging-db.example
    REHLA_STAGING_EXPECTED_DATABASE=rehla_staging

This module only parses configuration. It does not connect to a database.
Connection metadata exposed through :class:`StagingTarget` is sanitized and
never contains a password or the full connection URL.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

STAGING_URL_ENV = "REHLA_STAGING_DATABASE_URL"
STAGING_CONFIRM_ENV = "REHLA_STAGING_CONFIRMED"
EXPECTED_HOST_ENV = "REHLA_STAGING_EXPECTED_HOST"
EXPECTED_DATABASE_ENV = "REHLA_STAGING_EXPECTED_DATABASE"
PRODUCTION_URL_ENV = "DATABASE_URL"

_ALLOWED_BACKENDS = {"postgresql", "postgres"}


class StagingConfigError(RuntimeError):
    """The staging target is missing, unsafe, or ambiguous."""


@dataclass(frozen=True)
class StagingTarget:
    """A parsed staging URL plus sanitized metadata safe for logs."""

    url: str
    driver: str
    host: str | None
    port: int | None
    database: str | None
    username_set: bool
    password_set: bool

    def safe_metadata(self) -> dict[str, object]:
        """Return connection metadata with credentials removed."""
        return {
            "driver": self.driver,
            "host": self.host,
            "port": self.port,
            "database": self.database,
            "username_set": self.username_set,
            "password_set": self.password_set,
        }

    def __str__(self) -> str:
        host = self.host or "<no-host>"
        port = f":{self.port}" if self.port else ""
        database = self.database or "<no-database>"
        return f"{self.driver}://{host}{port}/{database}"


def _parse_url(raw: str, *, label: str) -> URL:
    try:
        return make_url(raw.strip())
    except (ArgumentError, ValueError) as exc:
        raise StagingConfigError(f"{label} is not a valid database URL.") from exc


def _identity(url: URL) -> tuple[str | None, int | None, str | None]:
    """Physical target identity; credentials do not make a database distinct."""
    return (url.host, url.port, url.database)


def resolve_staging_target(
    environ: Mapping[str, str] | None = None,
) -> StagingTarget:
    """Return the validated staging target or raise ``StagingConfigError``.

    ``DATABASE_URL`` is read only to prove the staging target is different; it
    is never used as a fallback connection string.
    """
    env = os.environ if environ is None else environ

    if str(env.get(STAGING_CONFIRM_ENV, "")).strip() != "1":
        raise StagingConfigError(
            f"{STAGING_CONFIRM_ENV}=1 is required after staging isolation is verified."
        )

    raw_staging = str(env.get(STAGING_URL_ENV, "") or "").strip()
    if not raw_staging:
        raise StagingConfigError(
            f"{STAGING_URL_ENV} is not set; falling back to {PRODUCTION_URL_ENV} is not allowed."
        )

    staging = _parse_url(raw_staging, label=STAGING_URL_ENV)
    if staging.get_backend_name() not in _ALLOWED_BACKENDS:
        raise StagingConfigError(
            f"{STAGING_URL_ENV} must use PostgreSQL, not {staging.get_backend_name()!r}."
        )
    if not staging.host or not staging.database:
        raise StagingConfigError(
            f"{STAGING_URL_ENV} must include an explicit host and database name."
        )

    raw_production = str(env.get(PRODUCTION_URL_ENV, "") or "").strip()
    if raw_production:
        production = _parse_url(raw_production, label=PRODUCTION_URL_ENV)
        if raw_staging == raw_production or _identity(staging) == _identity(production):
            raise StagingConfigError(
                f"{STAGING_URL_ENV} points at the same target as {PRODUCTION_URL_ENV}."
            )

    expected_host = str(env.get(EXPECTED_HOST_ENV, "") or "").strip()
    if expected_host and (staging.host or "").casefold() != expected_host.casefold():
        raise StagingConfigError(
            f"Staging host does not match {EXPECTED_HOST_ENV}; refusing to connect."
        )

    expected_database = str(env.get(EXPECTED_DATABASE_ENV, "") or "").strip()
    if expected_database and (staging.database or "") != expected_database:
        raise StagingConfigError(
            f"Staging database does not match {EXPECTED_DATABASE_ENV}; refusing to connect."
        )

    return StagingTarget(
        url=raw_staging,
        driver=staging.drivername,
        host=staging.host,
        port=staging.port,
        database=staging.database,
        username_set=bool(staging.username),
        password_set=bool(staging.password),
    )


__all__ = [
    "EXPECTED_DATABASE_ENV",
    "EXPECTED_HOST_ENV",
    "StagingConfigError",
    "StagingTarget",
    "STAGING_CONFIRM_ENV",
    "STAGING_URL_ENV",
    "resolve_staging_target",
]
