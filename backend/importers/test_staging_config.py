"""Safety tests for the dedicated staging database configuration.

These tests never open a database connection. They prove that apply mode
refuses ambiguous or unsafe targets and that metadata is always sanitized.
"""

from __future__ import annotations

import pytest

from importers.staging import (
    EXPECTED_DATABASE_ENV,
    EXPECTED_HOST_ENV,
    STAGING_CONFIRM_ENV,
    STAGING_URL_ENV,
    StagingConfigError,
    resolve_staging_target,
)

STAGING_URL = "postgresql://staging_user:staging_secret@staging.example:5432/rehla_staging"
PRODUCTION_URL = "postgresql://prod_user:prod_secret@production.example:5432/rehla_prod"


def _env(**overrides):
    values = {
        STAGING_CONFIRM_ENV: "1",
        STAGING_URL_ENV: STAGING_URL,
        "DATABASE_URL": PRODUCTION_URL,
    }
    values.update(overrides)
    return {key: value for key, value in values.items() if value is not None}


def test_dedicated_staging_variable_is_required_even_when_database_url_is_set():
    env = _env(**{STAGING_URL_ENV: None})

    with pytest.raises(StagingConfigError, match=STAGING_URL_ENV):
        resolve_staging_target(env)


def test_legacy_staging_variable_is_not_used_as_a_fallback():
    env = _env(**{STAGING_URL_ENV: None})
    env["STAGING_DATABASE_URL"] = STAGING_URL

    with pytest.raises(StagingConfigError, match=STAGING_URL_ENV):
        resolve_staging_target(env)


def test_confirmation_flag_is_required():
    with pytest.raises(StagingConfigError, match=STAGING_CONFIRM_ENV):
        resolve_staging_target(_env(**{STAGING_CONFIRM_ENV: "0"}))


def test_exact_production_url_is_rejected():
    with pytest.raises(StagingConfigError, match="same target"):
        resolve_staging_target(_env(**{STAGING_URL_ENV: PRODUCTION_URL}))


def test_same_host_and_database_is_rejected_even_with_other_credentials():
    same_target = "postgresql://other_user:other_secret@production.example:5432/rehla_prod"

    with pytest.raises(StagingConfigError, match="same target"):
        resolve_staging_target(_env(**{STAGING_URL_ENV: same_target}))


def test_non_postgresql_staging_url_is_rejected():
    with pytest.raises(StagingConfigError, match="PostgreSQL"):
        resolve_staging_target(_env(**{STAGING_URL_ENV: "sqlite:///staging.db"}))


def test_malformed_staging_url_is_rejected():
    with pytest.raises(StagingConfigError, match="not a valid database URL"):
        resolve_staging_target(_env(**{STAGING_URL_ENV: "not a url"}))


def test_safe_metadata_never_exposes_credentials():
    target = resolve_staging_target(_env())

    metadata = target.safe_metadata()
    rendered = f"{target} {metadata}"

    assert "staging_secret" not in rendered
    assert STAGING_URL not in rendered
    assert metadata == {
        "driver": "postgresql",
        "host": "staging.example",
        "port": 5432,
        "database": "rehla_staging",
        "username_set": True,
        "password_set": True,
    }


def test_expected_target_assertions_accept_the_intended_target():
    target = resolve_staging_target(
        _env(
            **{
                EXPECTED_HOST_ENV: "STAGING.EXAMPLE",
                EXPECTED_DATABASE_ENV: "rehla_staging",
            }
        )
    )

    assert target.host == "staging.example"
    assert target.database == "rehla_staging"


def test_expected_host_mismatch_is_rejected():
    with pytest.raises(StagingConfigError, match=EXPECTED_HOST_ENV):
        resolve_staging_target(_env(**{EXPECTED_HOST_ENV: "production.example"}))


def test_expected_database_mismatch_is_rejected():
    with pytest.raises(StagingConfigError, match=EXPECTED_DATABASE_ENV):
        resolve_staging_target(_env(**{EXPECTED_DATABASE_ENV: "rehla_prod"}))


def test_database_url_is_optional_for_parsing_but_not_required_as_fallback():
    target = resolve_staging_target(_env(**{"DATABASE_URL": None}))

    assert target.database == "rehla_staging"
