
import re
from typing import Optional
from datetime import datetime

from rapidfuzz import fuzz, process
from sqlalchemy import func

from database import SessionLocal
from models.place import Place


def get_places(city: Optional[str] = None):
    db = SessionLocal()

    try:
        query = db.query(Place).filter(Place.is_active.is_(True))

        if city:
            resolved_city = resolve_city_name(db, city)
            if resolved_city is None:
                return []
            query = query.filter(func.lower(Place.city) == resolved_city.lower())

        places = query.all()

        return [
            {
                "id": str(place.id),
                "name": place.name,
                "description": place.description,
                "city": place.city,
                "address": place.address,
                "category": place.category,
                "latitude": place.latitude,
                "longitude": place.longitude,
                "ticket_price": place.ticket_price,
                "opening_hours": place.opening_hours,
                "average_visit": place.average_visit,
            }
            for place in places
        ]

    finally:
        db.close()


def normalize_name(name: str) -> str:
    """Normalize names before comparing them."""
    return " ".join(name.strip().lower().split())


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
    if not city or not city.strip():
        return None

    requested = normalize_name(city)
    cities = _active_cities(db)
    by_name = {normalize_name(name): name for name in cities}

    if requested in by_name:
        return by_name[requested]

    for normalized, original in by_name.items():
        if re.search(
            rf"(?<![a-z0-9]){re.escape(normalized)}(?![a-z0-9])",
            requested,
        ):
            return original

    return None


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

    requested_words = _words(interest)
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


def match_place_name(requested_name: str, city_places: list[dict]):
    normalized_input = normalize_name(requested_name)

    exact_matches = [
        place for place in city_places
        if normalize_name(place["name"]) == normalized_input
    ]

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

    names = [normalize_name(place["name"]) for place in city_places]
    ranked_results = process.extract(
        normalized_input,
        names,
        scorer=fuzz.WRatio,
        limit=5,
        score_cutoff=60,
    )
    candidates = [
        {
            **city_places[index],
            "similarity": score,
        }
        for _, score, index in ranked_results
    ]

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

        # Search by name
        if name:
            query = query.filter(
                func.lower(Place.name).contains(name.lower())
            )

        # Filter by city
        if city:
            resolved_city = resolve_city_name(db, city)
            if resolved_city is None:
                return []
            query = query.filter(
                func.lower(Place.city) == resolved_city.lower()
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

            results.append({
                "id": str(place.id),
                "name": place.name,
                "description": place.description,
                "city": place.city,
                "address": place.address,
                "category": place.category,
                "latitude": place.latitude,
                "longitude": place.longitude,
                "ticket_price": place.ticket_price,
                "opening_hours": place.opening_hours,
                "average_visit": place.average_visit,
            })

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

        return {
            "id": str(place.id),
            "name": place.name,
            "description": place.description,
            "city": place.city,
            "address": place.address,
            "category": place.category,
            "latitude": place.latitude,
            "longitude": place.longitude,
            "ticket_price": place.ticket_price,
            "opening_hours": place.opening_hours,
            "average_visit": place.average_visit,
        }

    finally:
        db.close()
