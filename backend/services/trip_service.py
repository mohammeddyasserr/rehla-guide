from backend.database import database
from backend.models.trip import TripCreate


class TripService:
    @staticmethod
    def create_trip(payload: TripCreate) -> dict:
        trip = database.create_trip(payload.model_dump())
        return trip

    @staticmethod
    def list_trips() -> list[dict]:
        return database.list_trips()

    @staticmethod
    def get_trip(trip_id: str) -> dict | None:
        return database.get_trip(trip_id)


trip_service = TripService()
