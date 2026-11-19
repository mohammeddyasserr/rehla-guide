from __future__ import annotations

from copy import deepcopy
from typing import Any
from uuid import uuid4


class InMemoryDatabase:
    def __init__(self) -> None:
        self.trips: dict[str, dict[str, Any]] = {}

    def create_trip(self, data: dict[str, Any]) -> dict[str, Any]:
        trip_id = str(uuid4())
        trip = {"id": trip_id, **deepcopy(data)}
        self.trips[trip_id] = trip
        return deepcopy(trip)

    def list_trips(self) -> list[dict[str, Any]]:
        return deepcopy(list(self.trips.values()))

    def get_trip(self, trip_id: str) -> dict[str, Any] | None:
        trip = self.trips.get(trip_id)
        return deepcopy(trip) if trip else None


database = InMemoryDatabase()
