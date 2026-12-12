"""Single source of truth for destinations.

Every destination name, Arabic display name, alias, and region comes from the
places table plus the small data file in ``backend/data/city_profiles.json``.
There is deliberately no per-city ``if`` rule anywhere in the planner: adding a
row with a new ``city`` value to the database makes it selectable immediately.
The profile file only improves display/aliases; an unprofiled city still works
through its stored English name.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

from rapidfuzz import fuzz, process

_DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "city_profiles.json"

_ARABIC_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_ARABIC_LETTER = re.compile(r"[\u0600-\u06FF]")
# Word boundary for Arabic city matching. The full Arabic block also contains
# punctuation such as "؟" (U+061F), "،" (U+060C) and "؛" (U+061B); treating
# those as letters made "الأقصر؟" fail to match the city name.
_ARABIC_WORD_CHAR = r"[\u0621-\u063A\u0641-\u064A]"
_ARABIC_PREFIX = r"(?:[وفبكل]{0,3})?(?:ال|لل)?"


def normalize_city_text(text: Any) -> str:
    """Fold case, diacritics, tatweel, and Arabic hamza/taa variants."""
    value = _ARABIC_MARKS.sub("", str(text or ""))
    value = re.sub(r"[\u0623\u0625\u0622\u0671]", "\u0627", value)
    value = value.replace("\u0649", "\u064A").replace("\u0629", "\u0647")
    return " ".join(value.casefold().split())


@dataclass(frozen=True)
class CityRecord:
    name: str
    name_ar: str
    aliases: tuple[str, ...]
    region: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    place_count: int = 0
    sub_areas: tuple[str, ...] = ()
    # Cities that share one hotel base (for example Cairo and Giza). The value
    # comes from the data file; when it is absent the city is its own base.
    base_id: str | None = None
    # Editorial minimum for a meaningful visit (Luxor east and west bank).
    # It is a soft floor: the planner reports the shortfall instead of creating
    # empty days when the trip is too short.
    min_days: int = 1

    @property
    def id(self) -> str:
        slug = unicodedata.normalize("NFKD", self.name)
        slug = re.sub(r"[^a-z0-9]+", "-", slug.casefold()).strip("-")
        return slug or self.name.casefold()


@lru_cache(maxsize=1)
def _profiles() -> dict[str, Any]:
    try:
        with _DATA_PATH.open(encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _generated_aliases(value: str) -> set[str]:
    """Spelling variants a user may type for one name."""
    raw = " ".join(str(value or "").split())
    if not raw:
        return set()
    variants = {raw, raw.replace("-", " "), raw.replace("-", "")}
    folded = normalize_city_text(raw)
    variants.add(folded)
    if _ARABIC_LETTER.search(folded):
        if folded.startswith("ال") and len(folded) > 3:
            variants.add(folded[2:])
        elif len(folded) > 2:
            variants.add("ال" + folded)
        if folded.startswith("واحه "):
            variants.add(folded[len("واحه "):])
    return {variant for variant in variants if variant}


def _aliases_for(name: str, profile: dict[str, Any]) -> tuple[str, ...]:
    raw_aliases: list[str] = [name, *(profile.get("aliases") or [])]
    name_ar = str(profile.get("name_ar") or "").strip()
    if name_ar:
        raw_aliases.append(name_ar)
    variants: set[str] = set()
    for alias in raw_aliases:
        variants |= _generated_aliases(alias)
    return tuple(sorted(variants, key=lambda item: (-len(item), item)))


def _profile_city_records() -> list[CityRecord]:
    cities = _profiles().get("cities") or {}
    records = []
    for name, profile in cities.items():
        profile = profile if isinstance(profile, dict) else {}
        records.append(
            CityRecord(
                name=str(name),
                name_ar=str(profile.get("name_ar") or name),
                aliases=_aliases_for(str(name), profile),
                region=profile.get("region"),
                base_id=str(profile.get("base") or name),
                min_days=max(1, int(profile.get("min_days") or 1)),
            )
        )
    return records


def _db_city_records() -> list[CityRecord]:
    """Build the registry from active places. Raises when the DB is unavailable."""
    from database import SessionLocal
    from models.place import Place
    from agent.tools.itinerary_planning import median_point

    db = SessionLocal()
    try:
        rows = (
            db.query(Place)
            .filter(Place.is_active.is_(True), Place.city.isnot(None))
            .all()
        )
    finally:
        db.close()

    grouped: dict[str, list[Any]] = {}
    for place in rows:
        city = str(place.city or "").strip()
        if city:
            grouped.setdefault(city, []).append(place)

    profiles = _profiles().get("cities") or {}
    records: list[CityRecord] = []
    for city, places in grouped.items():
        profile = profiles.get(city) or {}
        if not isinstance(profile, dict):
            profile = {}

        arabic_name = str(profile.get("name_ar") or "").strip()
        for place in places:
            metadata = getattr(place, "place_metadata", None) or {}
            if arabic_name:
                break
            if isinstance(metadata, dict):
                raw = metadata.get("raw") if isinstance(metadata.get("raw"), dict) else {}
                arabic_name = str(
                    metadata.get("city_ar")
                    or metadata.get("city_name_ar")
                    or raw.get("city_ar")
                    or raw.get("city_name_ar")
                    or ""
                ).strip()

        points = [
            (float(place.latitude), float(place.longitude))
            for place in places
            if place.latitude is not None and place.longitude is not None
        ]
        latitude, longitude = median_point(points) if points else (None, None)

        sub_areas: list[str] = []
        for place in places:
            metadata = getattr(place, "place_metadata", None) or {}
            raw = metadata.get("raw") if isinstance(metadata.get("raw"), dict) else {}
            value = metadata.get("sub_area") or raw.get("sub_area")
            if value and str(value) not in sub_areas:
                sub_areas.append(str(value))

        aliases = set(_aliases_for(city, profile))
        if arabic_name:
            # A city that exists only in the places table (no profile entry)
            # still gets its Arabic name from place metadata. Without this,
            # "عاوز أروح اتلانتيس" could not resolve a newly imported city
            # even though its Arabic name was stored with its places.
            aliases |= _generated_aliases(arabic_name)
        records.append(
            CityRecord(
                name=city,
                name_ar=arabic_name or city,
                aliases=tuple(sorted(aliases, key=lambda item: (-len(item), item))),
                region=profile.get("region"),
                latitude=latitude,
                longitude=longitude,
                place_count=len(places),
                sub_areas=tuple(sub_areas),
                base_id=str(profile.get("base") or city),
            )
        )
    return records


_CACHE: tuple[float, tuple[CityRecord, ...]] | None = None
_CACHE_TTL_SECONDS = 10.0


def reset_city_registry() -> None:
    """Drop the cache after an import or a test changes the places table."""
    global _CACHE
    _CACHE = None


def get_cities(force: bool = False) -> list[CityRecord]:
    """All active DB cities, ordered by importance then name."""
    global _CACHE
    now = time.monotonic()
    if not force and _CACHE is not None and now - _CACHE[0] < _CACHE_TTL_SECONDS:
        return list(_CACHE[1])
    try:
        records = _db_city_records()
    except Exception:
        # Unit/CLI contexts may not have a reachable database. Falling back to
        # the profile file keeps name resolution deterministic; the planner
        # itself never runs without a DB.
        records = _profile_city_records()
    records.sort(key=lambda record: (-record.place_count, record.name.casefold()))
    _CACHE = (now, tuple(records))
    return list(records)


def build_city_records(
    names: Iterable[str],
    coordinates: dict[str, tuple[float, float]] | None = None,
) -> list[CityRecord]:
    """Build records from an explicit city list (used by tools and tests)."""
    profiles = _profiles().get("cities") or {}
    records: list[CityRecord] = []
    seen: set[str] = set()
    for raw in names:
        name = str(raw or "").strip()
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        profile = profiles.get(name) or {}
        if not isinstance(profile, dict):
            profile = {}
        point = (coordinates or {}).get(name)
        records.append(
            CityRecord(
                name=name,
                name_ar=str(profile.get("name_ar") or name),
                aliases=_aliases_for(name, profile),
                region=profile.get("region"),
                latitude=point[0] if point else None,
                longitude=point[1] if point else None,
                base_id=str(profile.get("base") or name),
                min_days=max(1, int(profile.get("min_days") or 1)),
            )
        )
    return records


def city_base_ids(names: Iterable[str] | None = None) -> dict[str, str]:
    """Map each city to the hotel base it shares with other cities.

    The value is read from ``city_profiles.json`` so a shared base (Cairo and
    Giza) is data, not a branch in the planner. An unknown city is its own
    base, which keeps newly imported cities working with no code change.
    """
    profiles = _profiles().get("cities") or {}
    cities = [str(name) for name in (names if names is not None else profiles) if str(name)]
    return {
        city: str((profiles.get(city) or {}).get("base") or city)
        for city in cities
    }


def city_min_days() -> dict[str, int]:
    """Editorial minimum days per city, read from the city profile data."""
    profiles = _profiles().get("cities") or {}
    return {
        str(city): max(1, int((profile or {}).get("min_days") or 1))
        for city, profile in profiles.items()
        if isinstance(profile, dict)
    }


def min_days_for_base(cities: Iterable[str]) -> int:
    """Minimum days for a shared hotel base (sum of its cities' minimums)."""
    minimums = city_min_days()
    return max(
        1,
        sum(max(1, int(minimums.get(str(city)) or 1)) for city in cities),
    )


def base_id_for_city(city: str) -> str:
    profiles = _profiles().get("cities") or {}
    profile = profiles.get(city) or {}
    return str(profile.get("base") or city)


def _alias_match(alias: str, folded: str) -> re.Match[str] | None:
    alias = normalize_city_text(alias)
    if not alias:
        return None
    if _ARABIC_LETTER.search(alias):
        return re.search(
            rf"(?<!{_ARABIC_WORD_CHAR}){_ARABIC_PREFIX}{re.escape(alias)}(?!{_ARABIC_WORD_CHAR})",
            folded,
        )
    return re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", folded)


def find_cities_in_text(
    text: str,
    cities: Sequence[CityRecord] | None = None,
) -> list[CityRecord]:
    """Every city named in ``text``, in the order the user wrote them."""
    folded = normalize_city_text(text)
    if not folded:
        return []
    hits: list[tuple[int, int, CityRecord]] = []
    for city in (cities if cities is not None else get_cities()):
        for alias in city.aliases:
            match = _alias_match(alias, folded)
            if match is None:
                continue
            hits.append((match.start(), -len(alias), city))
    found: list[CityRecord] = []
    for _position, _negative_length, city in sorted(hits, key=lambda item: (item[0], item[1])):
        if city.name not in {existing.name for existing in found}:
            found.append(city)
    return found


def find_city_names(
    text: str,
    cities: Sequence[CityRecord] | None = None,
) -> list[str]:
    return [city.name for city in find_cities_in_text(text, cities)]


def resolve_city(
    text: Any,
    cities: Sequence[CityRecord] | None = None,
    *,
    fuzzy: bool = True,
) -> CityRecord | None:
    """Resolve a single city name, tolerating spelling variants and typos."""
    value = str(text or "").strip()
    if not value:
        return None
    pool = list(cities if cities is not None else get_cities())
    folded = normalize_city_text(value).strip(" .,!?؟،")
    for city in pool:
        if folded in {normalize_city_text(alias) for alias in city.aliases}:
            return city

    mentioned = find_cities_in_text(value, pool)
    if len(mentioned) == 1:
        return mentioned[0]
    if len(mentioned) > 1:
        return mentioned[0]
    if not fuzzy or not pool or len(folded.split()) > 5:
        return None

    scored = []
    for city in pool:
        score = max(
            (fuzz.WRatio(folded, normalize_city_text(alias)) for alias in city.aliases),
            default=0.0,
        )
        if city.name_ar:
            score = max(score, fuzz.WRatio(folded, normalize_city_text(city.name_ar)))
        scored.append((score, city))
    scored.sort(key=lambda item: (-item[0], item[1].name.casefold()))
    if scored and scored[0][0] >= 88 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 6):
        return scored[0][1]
    return None


def city_alias_map(cities: Sequence[CityRecord] | None = None) -> dict[str, tuple[str, ...]]:
    return {city.name: city.aliases for city in (cities if cities is not None else get_cities())}


def all_city_names() -> list[str]:
    return [city.name for city in get_cities()]


def country_profiles() -> dict[str, dict[str, Any]]:
    countries = _profiles().get("countries") or {}
    return {
        str(name): dict(profile)
        for name, profile in countries.items()
        if isinstance(profile, dict)
    }


def _country_aliases(country: str) -> tuple[str, ...]:
    profile = country_profiles().get(country) or {}
    values = [country, *(profile.get("aliases") or [])]
    variants: set[str] = set()
    for value in values:
        variants |= _generated_aliases(str(value))
    return tuple(sorted(variants, key=lambda item: (-len(item), item)))


def is_country_name(value: Any) -> bool:
    folded = normalize_city_text(value).strip(" .,!?؟،")
    return any(
        folded in {normalize_city_text(alias) for alias in _country_aliases(country)}
        for country in country_profiles()
    )


def country_for_text(text: str) -> str | None:
    """The country explicitly named in a message, ignoring district names."""
    folded = normalize_city_text(text)
    for phrase in _profiles().get("false_friends") or []:
        folded = folded.replace(normalize_city_text(phrase), " ")
    for country in country_profiles():
        if any(_alias_match(alias, folded) for alias in _country_aliases(country)):
            return country
    return None


def default_base(country: str = "Egypt") -> str | None:
    profile = country_profiles().get(country) or {}
    value = profile.get("default_base")
    return str(value) if value else None


def localize_city_name(value: Any, lang: Any) -> str:
    """Arabic display name for one canonical city (or country)."""
    text = str(value or "").strip()
    if not text or str(lang).lower().startswith("en"):
        return text
    for country, profile in country_profiles().items():
        if text.casefold() == country.casefold():
            return str(profile.get("name_ar") or text)
    for city in get_cities():
        if text.casefold() == city.name.casefold():
            return city.name_ar
    return text


# Scope words. These are language data, not city rules: they apply to every
# destination the database contains. "كل المعالم" / "all attractions" is
# deliberately absent: that means "all places" (no interest filter), not "all
# cities"; it is still an all-places signal in `asks_for_all_places`.
_ALL_CITY_PHRASES = (
    "كل المدن",
    "كل مدينه",
    "كل حاجه",
    "كل حاجة",
    "كل مكان",
    "كل الاماكن",
    "كل الأماكن",
    "كل اماكن",
    "مصر كلها",
    "كل مصر",
    "كل حته",
    "كل حتة",
    "all cities",
    "all places",
    "all attractions",
    "all of egypt",
    "all egypt",
    "whole country",
    "whole of egypt",
    "everything",
    "everywhere",
    "every city",
    "every place",
)


def asks_for_everything(text: str) -> bool:
    folded = normalize_city_text(text)
    return any(normalize_city_text(phrase) in folded for phrase in _ALL_CITY_PHRASES)


def asks_for_all_places(text: str) -> bool:
    folded = normalize_city_text(text)
    country_only = {
        normalize_city_text(phrase)
        for phrase in (
            "مصر كلها", "كل مصر", "all of egypt", "all egypt", "whole country",
            "whole of egypt",
        )
    }
    phrases = [
        phrase
        for phrase in _ALL_CITY_PHRASES
        if normalize_city_text(phrase) not in country_only
    ] + ["كل المعالم", "كل معالم", "كل معالم مصر", "معالم مصر"]
    return any(normalize_city_text(phrase) in folded for phrase in phrases)


__all__ = [
    "CityRecord",
    "all_city_names",
    "asks_for_all_places",
    "asks_for_everything",
    "build_city_records",
    "city_alias_map",
    "country_for_text",
    "country_profiles",
    "default_base",
    "find_cities_in_text",
    "find_city_names",
    "get_cities",
    "is_country_name",
    "localize_city_name",
    "normalize_city_text",
    "reset_city_registry",
    "resolve_city",
]
