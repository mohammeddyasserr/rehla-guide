"""The city registry must learn a city from the places table alone.

This is the generality guarantee for G1: adding one row with a new ``city`` to
the database makes that city extractable from a message, searchable, and
selectable by the planner without editing an alias table anywhere.
"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    JSON,
    String,
    create_engine,
)
from sqlalchemy.orm import declarative_base, sessionmaker


BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in os.environ.get("PYTHONPATH", ""):
    import sys

    if BACKEND_DIR not in sys.path:
        sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.collector.extraction import extract_trip_updates
from agent.agents.places.agent import places_agent
from agent.tools import places_tools
from agent.tools.city_registry import (
    find_city_names,
    get_cities,
    reset_city_registry,
)


_TestBase = declarative_base()


class _TestPlace(_TestBase):
    """SQLite-compatible mirror of ``models.place.Place`` for the test DB."""

    __tablename__ = "places"

    id = Column(String, primary_key=True)
    external_id = Column(String)
    name = Column(String)
    name_ar = Column(String)
    description = Column(String)
    description_ar = Column(String)
    city = Column(String)
    address = Column(String)
    category = Column(JSON)
    latitude = Column(Float)
    longitude = Column(Float)
    ticket_price = Column(JSON)
    opening_hours = Column(JSON)
    average_visit = Column(Integer)
    place_metadata = Column("metadata", JSON)
    price_status = Column(String)
    hours_status = Column(String)
    documents = Column(JSON)
    is_active = Column(Boolean)


class SyntheticCityTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        _TestBase.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        session = self.Session()
        session.add(
            _TestPlace(
                id="synthetic-1",
                external_id="synthetic_001",
                name="New City Landmark",
                name_ar=None,
                description="A landmark in a city that exists only in the DB.",
                description_ar=None,
                city="New City",
                address="New City",
                category={"main": "historical", "subcategories": ["history"]},
                latitude=30.0,
                longitude=31.0,
                ticket_price={"foreigner_adult": 100},
                opening_hours={},
                average_visit=90,
                place_metadata={},
                price_status="known",
                hours_status="unknown",
                documents=[],
                is_active=True,
            )
        )
        session.commit()
        session.close()

        self.patches = [
            patch("database.SessionLocal", self.Session),
            patch.object(places_tools, "SessionLocal", self.Session),
            patch.object(places_tools, "Place", _TestPlace),
            patch("models.place.Place", _TestPlace),
        ]
        for item in self.patches:
            item.start()
        reset_city_registry()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for item in reversed(self.patches):
            item.stop()
        reset_city_registry()
        self.engine.dispose()

    def test_new_db_city_is_a_registry_city(self):
        self.assertIn("New City", [city.name for city in get_cities()])

    def test_new_db_city_is_extracted_from_a_message(self):
        self.assertIn("New City", find_city_names("I want to visit New City"))
        self.assertEqual(
            extract_trip_updates("Plan 2 days in New City")["destination"],
            "New City",
        )

    def test_new_db_city_is_searchable(self):
        session = self.Session()
        try:
            self.assertEqual(
                places_tools.resolve_city_names(session, "New City"),
                ["New City"],
            )
            found = places_tools.get_places(city="New City")
            self.assertEqual([place["name"] for place in found], ["New City Landmark"])
        finally:
            session.close()

    def test_new_db_city_is_plannable(self):
        result = places_agent(
            {
                "response_language": "en",
                "trip_requirements": {
                    "destination": "New City",
                    "duration_days": 1,
                    "interests": [],
                },
            }
        )
        self.assertFalse(result.get("requires_user_input"))
        self.assertEqual(
            [place["id"] for place in result["selected_places"]],
            ["synthetic-1"],
        )


if __name__ == "__main__":
    unittest.main()
