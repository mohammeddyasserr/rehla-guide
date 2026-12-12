"""Deterministic "what is there in city X?" answers from the database.

The knowledge corpus is for descriptions, not for enumerating what exists. A
live reply that listed only one of three Sharm El-Sheikh places (and leaked
retrieval internals) came from asking the text model to reconstruct a list.
This module builds the list from the same active rows the planner uses, with
Arabic names and must-see places first, so the answer is complete and stable
for any city.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from agent.i18n import count_text, localize_city, state_language, t
from agent.tools.activities import activities_for_cities
from agent.tools.city_registry import find_city_names
from agent.tools.place_importance import importance_for, must_see_for
from agent.tools.places_tools import get_places

logger = logging.getLogger(__name__)

_LIST_NOUNS = (
    "اماكن", "أماكن", "معالم", "أنشطة", "انشطه", "أنشطه",
    "places", "attractions", "activities", "things to do", "what to see",
    "what can i see", "what can i do", "what should i do",
    "what should i see", "what is there to see", "what is there to do",
    "what is there in", "must see", "must-see", "top attractions",
    "sights",
)


def _normalize(text: str) -> str:
    return " ".join(str(text or "").casefold().split())


def _asks_for_places(text: str) -> bool:
    normalized = _normalize(text)
    return any(noun in normalized for noun in _LIST_NOUNS)


def _place_label(place: dict[str, Any], lang: str) -> str:
    name = (
        place.get("name_ar")
        if lang == "ar" and place.get("name_ar")
        else place.get("name")
    ) or place.get("name") or place.get("id")
    if must_see_for(place):
        return f"{name} ({t(lang, 'overview_must_see')})"
    return str(name)


def _sorted_places(places: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        places,
        key=lambda place: (
            0 if must_see_for(place) else 1,
            -importance_for(place),
            str(place.get("name") or ""),
        ),
    )


def build_places_overview(text: str, lang: str | None = None) -> str | None:
    """Return a complete DB-backed list for an "in city X" question.

    Returns ``None`` when the text is not a places/activities list question,
    names no known city, or the places table is unavailable, so normal routing
    continues instead of failing the whole turn.
    """
    lang = lang or "en"
    if not _asks_for_places(text):
        return None
    try:
        return _build_places_overview(text, lang)
    except Exception:  # noqa: BLE001 - a DB outage must not break routing
        logger.exception("Could not build the database places overview")
        return None


def _build_places_overview(text: str, lang: str) -> str | None:
    cities = find_city_names(text)
    if not cities:
        return None

    blocks: list[str] = []
    for city in cities:
        places = _sorted_places(get_places(city=city) or [])
        activities = activities_for_cities([city])
        label = localize_city(lang, city)
        lines: list[str] = []
        if places:
            lines.append(t(lang, "overview_places_heading", city=label))
            lines.extend(f"- {_place_label(place, lang)}" for place in places)
        if activities:
            lines.append(t(lang, "overview_activities_heading", city=label))
            lines.extend(
                f"- {activity.display_name(lang)}" for activity in activities
            )
        if not lines:
            lines.append(t(lang, "overview_no_data", city=label))
        blocks.append("\n".join(lines))

    intro = t(
        lang,
        "overview_intro",
        count=count_text(lang, "place", sum(len(get_places(city=city) or []) for city in cities)),
    )
    return intro + "\n\n" + "\n\n".join(blocks)


__all__ = ["build_places_overview"]
