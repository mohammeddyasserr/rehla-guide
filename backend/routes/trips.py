from fastapi import APIRouter

from backend.controllers.trip_controller import trip_controller
from backend.models.trip import Trip, TripCreate

router = APIRouter(prefix="/trips", tags=["trips"])


@router.post("", response_model=Trip, status_code=201)
def create_trip(payload: TripCreate) -> dict:
    return trip_controller.create(payload)


@router.get("", response_model=list[Trip])
def list_trips() -> list[dict]:
    return trip_controller.list()


@router.get("/{trip_id}", response_model=Trip)
def get_trip(trip_id: str) -> dict:
    return trip_controller.get(trip_id)
