
from typing import Optional
from datetime import datetime

from sqlalchemy import func

from database import SessionLocal
from models.place import Place


def get_places():
    db = SessionLocal()

    try:
        places = (
            db.query(Place)
            .filter(Place.is_active.is_(True))
            .all()
        )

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
            }
            for place in places
        ]

    finally:
        db.close()


def search_places(
    name: Optional[str] = None,
    city: Optional[str] = None,
    category: Optional[str] = None,
    day: Optional[str] = None,
    open_at: Optional[str] = None,
    limit: int = 10,
):
    db = SessionLocal()

    try:
        if limit < 1:
            raise ValueError("limit must be at least 1.")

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
            query = query.filter(
                func.lower(Place.city) == city.lower()
            )

        places = query.all()
        results = []

        for place in places:

            # Filter by category
            if category:
                place_category = place.category or {}

                main_category = place_category.get("main", "")
                subcategories = place_category.get(
                    "subcategories", []
                )

                category_match = (
                    category.lower() == main_category.lower()
                    or any(
                        category.lower() == sub.lower()
                        for sub in subcategories
                    )
                )

                if not category_match:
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
            })

        return results[:limit]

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
        }

    finally:
        db.close()
