"""Arabic-to-English city query expansion for cross-lingual retrieval.

The recovered corpus stores parallel Arabic (``::overview::1``) and English
(``::overview::0``) chunks. The Arabic city-overview chunks often describe the
city without naming it (for example, Luxor's Arabic chunk starts with
"الوصف: طيبة القديمة" and never contains "الأقصر"), so an Arabic query that
names the city can miss it entirely: the embedding model also reads "الأقصر"
as the comparative adjective "shorter".

Measured on the real 263-document corpus, appending the canonical English city
name moves the target city document from outside the top-7 to rank 1 for
"إيه أشهر المعالم السياحية في الأقصر؟" and "إيه أفضل الأماكن السياحية في أسوان؟"
while leaving English queries unchanged.

This module only rewrites the *search query*; it never mutates the corpus.
"""

from __future__ import annotations

import re

from agent.tools.city_registry import find_city_names, get_cities

_ARABIC_LETTER = re.compile(r"[\u0600-\u06FF]")
_ARABIC_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def _normalize(text: str) -> str:
    """Fold Arabic spelling variants so matching is stable."""
    text = _ARABIC_MARKS.sub("", str(text or ""))
    text = re.sub(r"[\u0623\u0625\u0622\u0671]", "\u0627", text)  # alef forms
    text = text.replace("\u0649", "\u064A").replace("\u0629", "\u0647")
    return " ".join(text.lower().split())


def city_aliases() -> dict[str, tuple[str, ...]]:
    """Canonical city -> recognised aliases, from the DB-backed registry."""
    return {city.name: city.aliases for city in get_cities()}


def detect_query_cities(query: str) -> list[str]:
    """Return the canonical English cities named in ``query`` (deduplicated)."""
    if not _normalize(query):
        return []
    return find_city_names(query)


# Cross-lingual topic expansion. Arabic price/hours questions otherwise miss
# the English "practical" chunks that actually hold the ticket prices and
# opening hours. The expansion changes only the search query.
_TOPIC_EXPANSIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("سعر", "أسعار", "اسعار", "السعر", "تذكرة", "تذاكر", "التذاكر", "تكلفة", "تكلفه", "رسوم"),
        "prices ticket entrance fee EGP",
    ),
    (
        ("مواعيد", "المواعيد", "ساعات", "يفتح", "يقفل", "مفتوح", "مغلق"),
        "opening hours",
    ),
    (
        ("أنشطة", "انشطة", "أفعل", "افعل", "أعمل", "اعمل", "زيارة"),
        "things to do activities",
    ),
    (
        ("معالم", "أماكن", "اماكن", "أثرية", "اثرية", "سياحية", "سياحيه"),
        "attractions landmarks",
    ),
)


def _topic_terms(query: str) -> str:
    normalized = _normalize(query)
    terms: list[str] = []
    for hints, expansion in _TOPIC_EXPANSIONS:
        if any(hint in normalized for hint in hints):
            terms.append(expansion)
    return " ".join(terms)


def expand_query(query: str) -> str:
    """Append canonical English city and topic terms to an Arabic query.

    English queries already match the English chunks and are returned
    unchanged. A city name that already appears in the query is not repeated.
    """
    if not query or not _ARABIC_LETTER.search(query):
        return query

    additions: list[str] = []
    cities = detect_query_cities(query)
    lowered = query.lower()
    additions.extend(
        city for city in cities if city.lower() not in lowered
    )
    topics = _topic_terms(query)
    if topics:
        additions.append(topics)

    if not additions:
        return query
    return f"{query.rstrip()} {' '.join(additions)}"


__all__ = ["city_aliases", "detect_query_cities", "expand_query"]
