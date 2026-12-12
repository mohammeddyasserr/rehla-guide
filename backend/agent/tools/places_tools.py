
import re
from typing import Optional
from datetime import datetime

from rapidfuzz import fuzz, process
from sqlalchemy import func, or_

from database import SessionLocal
from models.place import Place
from agent.tools.city_registry import (
    build_city_records,
    country_for_text,
    find_city_names,
    is_country_name,
)
from agent.tools.place_areas import sub_area_for
from agent.tools.place_importance import importance_for, must_see_for


def _serialize_place(place) -> dict:
    metadata = getattr(place, "place_metadata", None) or {}
    return {
        "id": str(place.id),
        "external_id": getattr(place, "external_id", None),
        "name": place.name,
        "name_ar": getattr(place, "name_ar", None),
        "description": place.description,
        "description_ar": getattr(place, "description_ar", None),
        "city": place.city,
        "address": place.address,
        "category": place.category,
        "latitude": place.latitude,
        "longitude": place.longitude,
        "ticket_price": place.ticket_price,
        "opening_hours": place.opening_hours,
        "average_visit": place.average_visit,
        "price_status": getattr(place, "price_status", "unknown"),
        "hours_status": getattr(place, "hours_status", "unknown"),
        "importance": importance_for(place),
        "must_see": must_see_for(place),
        "sub_area": sub_area_for(
            place.city,
            getattr(place, "external_id", None),
            place.name,
            metadata,
        ),
    }


def get_places(city: Optional[str] = None):
    db = SessionLocal()

    try:
        query = db.query(Place).filter(Place.is_active.is_(True))

        if city:
            resolved_cities = resolve_city_names(db, city)
            if not resolved_cities:
                return []
            query = query.filter(
                func.lower(Place.city).in_([name.lower() for name in resolved_cities])
            )

        return [_serialize_place(place) for place in query.all()]

    finally:
        db.close()


_ARABIC_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def _normalize_arabic(text: str) -> str:
    """Fold common Arabic spelling variants so matching is script-insensitive."""
    text = _ARABIC_MARKS.sub("", text)
    text = re.sub(r"[إأآٱ]", "ا", text)
    return text.replace("ى", "ي").replace("ة", "ه")


def normalize_name(name: str) -> str:
    """Normalize English and Arabic names before comparing them."""
    text = " ".join(str(name or "").strip().lower().split())
    return _normalize_arabic(text)


CATEGORY_ALIASES = {
    "تاريخي": "historical", "تاريخية": "historical", "تاريخيه": "historical",
    "متحف": "museum", "متاحف": "museum",
    "ديني": "religious", "دينية": "religious", "دينيه": "religious",
    "طبيعة": "nature", "طبيعه": "nature", "طبيعي": "nature",
    "ترفيهي": "recreational", "ترفيهية": "recreational", "ترفيهيه": "recreational",
    "ثقافي": "cultural", "ثقافية": "cultural", "ثقافيه": "cultural",
}

_CATEGORY_ALIASES_NORMALIZED = {
    normalize_name(alias): canonical for alias, canonical in CATEGORY_ALIASES.items()
}


def _active_cities(db) -> list[str]:
    rows = (
        db.query(Place.city)
        .filter(Place.is_active.is_(True), Place.city.isnot(None))
        .distinct()
        .all()
    )
    return [row[0] for row in rows if row[0]]


def resolve_city_name(db, city: Optional[str]) -> Optional[str]:
    """Match a free-text destination such as "Cairo, Egypt" to a stored city."""
    names = resolve_city_names(db, city)
    return names[0] if names else None


def resolve_city_names(db, city: Optional[str]) -> list[str]:
    """Resolve one or more cities, including Arabic names and "Cairo and Giza".

    The list of valid cities comes from the places table, so a newly imported
    city is resolvable immediately. Names and Arabic spellings come from the
    DB-backed registry (with the profile file only improving display aliases).
    """
    if not city or not str(city).strip():
        return []

    stored = _active_cities(db)
    requested = str(city)

    if is_country_name(requested):
        return stored

    records = build_city_records(stored)
    names = find_city_names(requested, records)

    # A synthetic / newly imported city may not have a profile alias yet; its
    # stored English name is still matched directly.
    normalized = normalize_name(requested)
    for name in stored:
        if normalize_name(name) in normalized and name not in names:
            names.append(name)

    if names:
        return list(dict.fromkeys(names))

    # A phrase such as "all of Egypt" names the country, not a city.
    if country_for_text(requested):
        return stored
    return []


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [
        _stem(word)
        for word in re.findall(r"[a-z0-9\u0600-\u06FF]+", normalize_name(str(text)))
    ]


def _token_matches(left: str, right: str) -> bool:
    if left == right:
        return True
    if min(len(left), len(right)) >= 4 and (
        left.startswith(right) or right.startswith(left)
    ):
        return True
    return fuzz.ratio(left, right) >= 80


def category_matches(interest: str, category) -> bool:
    """Match a free-text interest to a place category or subcategory."""
    if not interest or not str(interest).strip():
        return False

    if isinstance(category, str):
        category = {"main": category, "subcategories": []}
    if not isinstance(category, dict):
        return False

    requested_words = [
        _CATEGORY_ALIASES_NORMALIZED.get(word, word)
        for word in _words(interest)
    ]
    if not requested_words:
        return False

    category_words: list[str] = []
    main = category.get("main")
    if main:
        category_words.extend(_words(main))
    for subcategory in category.get("subcategories") or []:
        category_words.extend(_words(subcategory))

    if not category_words:
        return False

    matched = sum(
        1
        for word in requested_words
        if any(_token_matches(word, candidate) for candidate in category_words)
    )
    return matched / len(requested_words) >= 0.5


def _place_names(place: dict) -> list[str]:
    names = [normalize_name(place.get("name"))]
    arabic = place.get("name_ar")
    if arabic:
        names.append(normalize_name(arabic))
    return [name for name in names if name]


def match_place_name(requested_name: str, city_places: list[dict]):
    normalized_input = normalize_name(requested_name)

    exact_matches = []
    for place in city_places:
        if normalized_input in _place_names(place):
            exact_matches.append(place)

    if len(exact_matches) == 1:
        return {
            "status": "exact_match",
            "place": exact_matches[0],
        }

    if len(exact_matches) > 1:
        return {
            "status": "requires_user_input",
            "candidates": exact_matches,
        }

    # Score both the English and Arabic name for each place, keeping the best.
    # Before fuzzy scoring, keep only places whose name actually contains the
    # requested phrase (or is contained by it). This stops "المتحف المصري"
    # from fuzzy-matching the National Museum of Egyptian Civilization.
    contained = [
        place
        for place in city_places
        if any(
            name and (normalized_input in name or name in normalized_input)
            for name in _place_names(place)
        )
    ]
    if len(contained) == 1:
        return {
            "status": "auto_match",
            "place": contained[0],
        }
    if contained:
        city_places = contained

    scored_names: list[tuple[str, dict]] = []
    for place in city_places:
        for name in _place_names(place):
            scored_names.append((name, place))

    ranked_results = process.extract(
        normalized_input,
        [name for name, _ in scored_names],
        scorer=fuzz.WRatio,
        limit=20,
        score_cutoff=60,
    )

    best_by_id: dict[str, dict] = {}
    for _, score, index in ranked_results:
        place = scored_names[index][1]
        place_id = str(place.get("id"))
        existing = best_by_id.get(place_id)
        if existing is None or score > existing["similarity"]:
            best_by_id[place_id] = {
                **place,
                "similarity": score,
            }

    candidates = sorted(
        best_by_id.values(),
        key=lambda item: item["similarity"],
        reverse=True,
    )[:5]

    if not candidates:
        return {
            "status": "no_match",
            "candidates": [],
        }

    best_score = candidates[0]["similarity"]
    second_score = (
        candidates[1]["similarity"] if len(candidates) > 1 else 0
    )

    if best_score >= 92 and best_score - second_score >= 10:
        return {
            "status": "auto_match",
            "place": candidates[0],
        }

    return {
        "status": "requires_user_input",
        "candidates": candidates,
    }


def search_places(
    name: Optional[str] = None,
    city: Optional[str] = None,
    category: Optional[str] = None,
    day: Optional[str] = None,
    open_at: Optional[str] = None,
):
    db = SessionLocal()

    try:
        # Validate requested time
        if open_at:
            if not day:
                raise ValueError(
                    "The day parameter is required when using open_at."
                )

            try:
                requested_time = datetime.strptime(
                    open_at, "%H:%M"
                ).time()
            except ValueError:
                raise ValueError(
                    "open_at must use HH:MM format, e.g. 14:30."
                )
        else:
            requested_time = None

        # Basic database query
        query = (
            db.query(Place)
            .filter(Place.is_active.is_(True))
        )

        # Search by English or Arabic name
        if name:
            needle = name.lower()
            query = query.filter(
                or_(
                    func.lower(Place.name).contains(needle),
                    func.lower(Place.name_ar).contains(needle),
                )
            )

        # Filter by one or more resolved cities
        if city:
            resolved_cities = resolve_city_names(db, city)
            if not resolved_cities:
                return []
            query = query.filter(
                func.lower(Place.city).in_([item.lower() for item in resolved_cities])
            )

        places = query.all()
        results = []

        for place in places:

            # Filter by category
            if category and not category_matches(category, place.category):
                continue

            # Filter by opening day and time
            if day:
                opening_hours = place.opening_hours or {}
                day_hours = opening_hours.get(day.lower())

                if not day_hours:
                    continue

                if requested_time is not None:
                    opening_time = datetime.strptime(
                        day_hours["open"], "%H:%M"
                    ).time()

                    closing_time = datetime.strptime(
                        day_hours["close"], "%H:%M"
                    ).time()

                    # Handle closing at midnight
                    if closing_time == datetime.strptime(
                        "00:00", "%H:%M"
                    ).time():
                        is_open = requested_time >= opening_time
                    else:
                        is_open = (
                            opening_time <= requested_time < closing_time
                        )

                    if not is_open:
                        continue

            results.append(_serialize_place(place))

        return results

    finally:
        db.close()


def get_place_by_id(place_id: str):
    db = SessionLocal()

    try:
        place = (
            db.query(Place)
            .filter(
                Place.id == place_id,
                Place.is_active.is_(True)
            )
            .first()
        )

        if not place:
            return None

        return _serialize_place(place)

    finally:
        db.close()
