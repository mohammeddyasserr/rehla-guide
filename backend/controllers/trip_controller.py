from fastapi import HTTPException

from backend.models.trip import TripCreate
from backend.services.trip_service import trip_service


class TripController:
    @staticmethod
    def create(payload: TripCreate) -> dict:
        return trip_service.create_trip(payload)

    @staticmethod
    def list() -> list[dict]:
        return trip_service.list_trips()

    @staticmethod
    def get(trip_id: str) -> dict:
        trip = trip_service.get_trip(trip_id)
        if trip is None:
            raise HTTPException(status_code=404, detail="Trip not found")
        return trip


trip_controller = TripController()
