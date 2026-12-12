"""Planner limits that used to be hard-coded in the solver.

Everything here is a configuration value so a new city or a different travel
style does not require editing scheduling logic. Values can be overridden with
environment variables (minutes are ``HH:MM``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, "").strip() or default))
    except (TypeError, ValueError):
        return default


def _clock_minutes(name: str, default: str) -> int:
    value = os.getenv(name, "").strip() or default
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError:
        parsed = datetime.strptime(default, "%H:%M")
    return parsed.hour * 60 + parsed.minute


@dataclass(frozen=True)
class PlannerConfig:
    """Generic planning constraints (no city names in the logic)."""

    cluster_km: float = 80.0
    day_start_min: int = 8 * 60
    day_end_min: int = 18 * 60
    lunch_min: int = 60
    min_items_per_day: int = 2
    target_day_end_min: int = 14 * 60
    max_user_warnings: int = 3
    min_major_visit_min: int = 60
    # A road leg at or above this distance is assumed to consume most of a
    # day, so a base reached by one needs a day of its own plus a visiting day.
    long_transfer_km: float = 400.0


def get_planner_config() -> PlannerConfig:
    return PlannerConfig(
        cluster_km=_env_float("PLANNER_CLUSTER_KM", 80.0),
        day_start_min=_clock_minutes("PLANNER_DAY_START", "08:00"),
        day_end_min=_clock_minutes("PLANNER_DAY_END", "18:00"),
        lunch_min=_env_int("PLANNER_LUNCH_MIN", 60),
        min_items_per_day=_env_int("PLANNER_MIN_ITEMS_PER_DAY", 2),
        target_day_end_min=_clock_minutes("PLANNER_TARGET_DAY_END", "14:00"),
        max_user_warnings=_env_int("PLANNER_MAX_USER_WARNINGS", 3),
        min_major_visit_min=_env_int("PLANNER_MIN_MAJOR_VISIT_MIN", 60),
        long_transfer_km=_env_float("PLANNER_LONG_TRANSFER_KM", 400.0),
    )


__all__ = ["PlannerConfig", "get_planner_config"]
