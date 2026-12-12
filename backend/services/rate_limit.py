"""Rate limiting for expensive API endpoints.

The default backend is process-local memory. That is intentionally simple and
safe for local development and tests, but it does **not** coordinate across
multiple workers or replicas. For any multi-worker deployment set
``RATE_LIMIT_BACKEND=redis`` and ``REDIS_URL`` (requires the optional
``redis`` package, see ``requirements-rate-limit.txt``). The Redis backend uses
one atomic ``INCR`` + ``EXPIRE`` script per key, so all workers share the same
counter.

Environment variables
---------------------
RATE_LIMIT_BACKEND              ``memory`` (default) or ``redis``.
REDIS_URL                       Required when the backend is ``redis``.
RATE_LIMIT_FAIL_OPEN            ``false`` (default): return 503 if Redis fails.
                                ``true``: allow the request and log the failure.
RATE_LIMIT_CHAT_PER_MINUTE      Chat sends per verified user (default 60).
RATE_LIMIT_AUTH_PER_MINUTE      Signup/login attempts per client IP (default 20).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable

from fastapi import Depends, HTTPException, Request, status

from services.auth import AuthenticatedUser, require_chat_user

logger = logging.getLogger(__name__)


class RateLimitUnavailable(RuntimeError):
    """The configured rate-limit backend could not be reached."""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after: int


class RateLimiter:
    """Minimal interface shared by the memory and Redis backends."""

    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        raise NotImplementedError


class InMemoryRateLimiter(RateLimiter):
    """Fixed-window limiter for a single process (development/tests only)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._windows: dict[str, tuple[float, int]] = {}

    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        now = self._clock()
        with self._lock:
            if len(self._windows) > 4096:
                expired = [name for name, (reset_at, _) in self._windows.items() if reset_at <= now]
                for name in expired:
                    self._windows.pop(name, None)

            reset_at, count = self._windows.get(key, (now + window_seconds, 0))
            if now >= reset_at:
                reset_at = now + window_seconds
                count = 0
            count += 1
            self._windows[key] = (reset_at, count)
            retry_after = max(1, int(reset_at - now + 0.999))
        return RateLimitDecision(
            allowed=count <= limit,
            remaining=max(0, limit - count),
            retry_after=retry_after,
        )


_REDIS_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


class RedisRateLimiter(RateLimiter):
    """Fixed-window limiter shared by every worker through Redis."""

    def __init__(self, url: str) -> None:
        try:
            import redis  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - exercised only with Redis
            raise RuntimeError(
                "RATE_LIMIT_BACKEND=redis requires the optional 'redis' package. "
                "Install backend/requirements-rate-limit.txt."
            ) from exc

        self._client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        try:
            self._client.ping()
        except Exception as exc:  # pragma: no cover - depends on a live Redis
            raise RateLimitUnavailable("Redis rate-limit backend is unreachable.") from exc

    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        try:
            count, ttl = self._client.eval(_REDIS_SCRIPT, 1, key, window_seconds)
        except Exception as exc:  # pragma: no cover - depends on a live Redis
            raise RateLimitUnavailable("Redis rate-limit backend failed.") from exc
        count = int(count)
        ttl = int(ttl) if ttl and int(ttl) > 0 else window_seconds
        return RateLimitDecision(
            allowed=count <= limit,
            remaining=max(0, limit - count),
            retry_after=max(1, ttl),
        )


def _int_env(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        logger.warning("Invalid %s; using %s", name, default)
        return default
    return max(1, value)


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class RateLimitConfig:
    chat_per_minute: int = 60
    auth_per_minute: int = 20

    @classmethod
    def from_env(cls) -> "RateLimitConfig":
        return cls(
            chat_per_minute=_int_env("RATE_LIMIT_CHAT_PER_MINUTE", 60),
            auth_per_minute=_int_env("RATE_LIMIT_AUTH_PER_MINUTE", 20),
        )


def build_rate_limiter_from_env() -> RateLimiter:
    """Create the configured backend, failing fast on an explicit bad config."""
    backend = os.getenv("RATE_LIMIT_BACKEND", "memory").strip().lower()
    if backend == "memory":
        if os.getenv("REDIS_URL"):
            logger.info("REDIS_URL is set but RATE_LIMIT_BACKEND=memory; using process-local limits.")
        return InMemoryRateLimiter()
    if backend == "redis":
        url = os.getenv("REDIS_URL")
        if not url:
            raise RuntimeError("RATE_LIMIT_BACKEND=redis requires REDIS_URL.")
        return RedisRateLimiter(url)
    raise RuntimeError(f"Unsupported RATE_LIMIT_BACKEND: {backend!r}")


def get_rate_limiter(app) -> RateLimiter:
    """Return the app limiter, creating a local one for tests/minimal apps."""
    limiter = getattr(app.state, "rate_limiter", None)
    if limiter is None:
        limiter = InMemoryRateLimiter()
        app.state.rate_limiter = limiter
    return limiter


def _client_ip(request: Request) -> str:
    # Only trust the socket peer. Proxy headers are deliberately ignored unless
    # the deployment terminates connections itself and sets a trusted header.
    return request.client.host if request.client else "unknown"


def _enforce(
    request: Request,
    *,
    scope: str,
    identity: str,
    limit: int,
    window_seconds: int = 60,
) -> None:
    limiter = get_rate_limiter(request.app)
    try:
        decision = limiter.hit(f"{scope}:{identity}", limit=limit, window_seconds=window_seconds)
    except RateLimitUnavailable:
        if _bool_env("RATE_LIMIT_FAIL_OPEN", default=False):
            logger.error("Rate-limit backend unavailable; allowing request (fail-open).")
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Request protection is temporarily unavailable. Try again shortly.",
        )

    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again shortly.",
            headers={"Retry-After": str(decision.retry_after)},
        )


def auth_rate_limit(request: Request) -> None:
    """Per-IP limit for signup/login."""
    _enforce(
        request,
        scope="auth",
        identity=_client_ip(request),
        limit=RateLimitConfig.from_env().auth_per_minute,
    )


def rate_limited_chat_user(
    request: Request,
    user: AuthenticatedUser = Depends(require_chat_user),
) -> AuthenticatedUser:
    """Verified chat user plus a per-user limit for plan generation."""
    _enforce(
        request,
        scope="chat",
        identity=f"user:{user.user_id}",
        limit=RateLimitConfig.from_env().chat_per_minute,
    )
    return user


__all__ = [
    "InMemoryRateLimiter",
    "RateLimitConfig",
    "RateLimitDecision",
    "RateLimiter",
    "RateLimitUnavailable",
    "RedisRateLimiter",
    "auth_rate_limit",
    "build_rate_limiter_from_env",
    "get_rate_limiter",
    "rate_limited_chat_user",
]
