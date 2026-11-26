"""Supabase Auth verification and application-role authorization.

Access tokens come from `Authorization: Bearer <token>` and are verified
locally against Supabase Auth:

* Asymmetric signing keys (RS256/ES256, the Supabase default for new
  projects) are fetched from `<SUPABASE_PROJECT_URL>/auth/v1/.well-known/jwks.json`.
* Projects still on the legacy shared secret (HS256) must set
  `SUPABASE_JWT_SECRET`; without it HS256 tokens are rejected.

Issuer (`<project>/auth/v1`), audience (`authenticated`), expiry, and subject
are always checked. The application role is read only from the verified
`app_metadata.role` claim, which only the service role / admin API can write.
`user_metadata` (user-editable) and Supabase's own `role` claim
(`authenticated`) are never used as the application role.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger(__name__)

CHAT_APP_ROLE = "user"
_ASYMMETRIC_ALGORITHMS = ("RS256", "ES256")
_SHARED_SECRET_ALGORITHM = "HS256"
_DEFAULT_AUDIENCE = "authenticated"


class AuthError(Exception):
    """The token is missing, malformed, or failed verification."""


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: UUID
    claims: dict[str, Any] = field(repr=False)

    @property
    def app_role(self) -> str | None:
        """Application role from verified, server-controlled app_metadata only."""
        app_metadata = self.claims.get("app_metadata")
        if not isinstance(app_metadata, dict):
            return None
        role = app_metadata.get("role")
        return role if isinstance(role, str) else None


class SupabaseTokenVerifier:
    def __init__(
        self,
        project_url: str,
        jwt_secret: str | None = None,
        audience: str = _DEFAULT_AUDIENCE,
        jwks_client: Any | None = None,
        leeway_seconds: int = 30,
    ) -> None:
        project_url = (project_url or "").rstrip("/")
        if not project_url.startswith("https://"):
            raise RuntimeError(
                "SUPABASE_PROJECT_URL must be the Supabase project URL "
                "(https://<project-ref>.supabase.co), not a Postgres connection string."
            )
        self.issuer = f"{project_url}/auth/v1"
        self.audience = audience
        self.jwt_secret = jwt_secret or None
        self.leeway_seconds = leeway_seconds
        self._jwks_client = jwks_client or jwt.PyJWKClient(
            f"{self.issuer}/.well-known/jwks.json",
            cache_keys=True,
            lifespan=600,
            timeout=5,
        )

    def verify(self, token: str) -> AuthenticatedUser:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError("malformed token") from exc

        algorithm = header.get("alg")
        if algorithm in _ASYMMETRIC_ALGORITHMS:
            try:
                key = self._jwks_client.get_signing_key_from_jwt(token).key
            except jwt.PyJWTError as exc:
                raise AuthError("signing key not found") from exc
        elif algorithm == _SHARED_SECRET_ALGORITHM and self.jwt_secret:
            key = self.jwt_secret
        else:
            # Includes "none" and HS256 when no shared secret is configured.
            raise AuthError(f"unsupported token algorithm {algorithm!r}")

        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=[algorithm],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway_seconds,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"invalid token: {exc}") from exc

        try:
            user_id = UUID(str(claims["sub"]))
        except (KeyError, ValueError) as exc:
            raise AuthError("token subject is not a user id") from exc
        # Supabase's database role claim: user sessions are "authenticated";
        # anon/service keys are not end-user sessions.
        if claims.get("role") != "authenticated":
            raise AuthError("token is not an authenticated user session")
        return AuthenticatedUser(user_id=user_id, claims=claims)


@lru_cache(maxsize=1)
def get_token_verifier() -> SupabaseTokenVerifier:
    project_url = os.getenv("SUPABASE_PROJECT_URL", "")
    if not project_url:
        raise RuntimeError(
            "SUPABASE_PROJECT_URL is not configured; it is required to verify "
            "Supabase access tokens for the chat API."
        )
    return SupabaseTokenVerifier(
        project_url=project_url,
        jwt_secret=os.getenv("SUPABASE_JWT_SECRET"),
    )


_bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str = "Not authenticated.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AuthenticatedUser:
    """Verified Supabase user from the bearer token; 401 when missing/invalid."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise _unauthorized()
    try:
        return get_token_verifier().verify(credentials.credentials)
    except AuthError as exc:
        logger.info("Rejected access token: %s", exc)
        raise _unauthorized("Invalid or expired access token.") from exc


def require_app_role(required_role: str):
    """Dependency factory: 403 unless the verified app_metadata role matches exactly."""

    def dependency(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
        if user.app_role != required_role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account is not allowed to use the chat.",
            )
        return user

    dependency.__name__ = f"require_{required_role}_role"
    return dependency


require_chat_user = require_app_role(CHAT_APP_ROLE)


__all__ = [
    "AuthError",
    "AuthenticatedUser",
    "CHAT_APP_ROLE",
    "SupabaseTokenVerifier",
    "get_current_user",
    "get_token_verifier",
    "require_app_role",
    "require_chat_user",
]
