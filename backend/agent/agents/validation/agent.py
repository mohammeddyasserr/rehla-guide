from __future__ import annotations

from datetime import datetime
from typing import Any


def _clock_minutes(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError:
        return None
    return parsed.hour * 60 + parsed.minute


def validation_agent(state: dict[str, Any]) -> dict[str, Any]:
	"""Validate schedule coverage, timing, duration, and hotel coordinates."""
	requirements = state.get("trip_requirements") or {}
	budget_summary = state.get("budget_summary") or {}
	trip_plan = state.get("trip_plan") or {}
	days = trip_plan.get("days") or []
	errors: list[str] = []

	duration = requirements.get("duration_days")
	if isinstance(duration, int) and not isinstance(duration, bool) and len(days) != duration:
		errors.append(f"Trip plan must contain {duration} days.")

	hotel = trip_plan.get("hotel") or {}
	for coordinate in ("latitude", "longitude"):
		value = hotel.get(coordinate)
		if not isinstance(value, (int, float)) or isinstance(value, bool):
			errors.append(f"Hotel {coordinate} is missing or invalid.")
		elif coordinate == "latitude" and not -90 <= value <= 90:
			errors.append("Hotel latitude is out of range.")
		elif coordinate == "longitude" and not -180 <= value <= 180:
			errors.append("Hotel longitude is out of range.")

	stops_by_id: dict[str, dict[str, Any]] = {}
	for day in days:
		previous_leave = 8 * 60
		for stop in day.get("stops") or []:
			place_id = stop.get("place_id")
			if place_id is not None:
				stops_by_id[str(place_id)] = stop
			arrive = _clock_minutes(stop.get("arrive"))
			leave = _clock_minutes(stop.get("leave"))
			travel = stop.get("travel_from_prev_min", 0)
			if not isinstance(travel, int) or isinstance(travel, bool) or travel < 0:
				travel = 0
			earliest_arrival = previous_leave + travel
			if arrive is None or leave is None:
				errors.append("Stop times must use HH:MM format.")
			elif arrive < earliest_arrival:
				errors.append(f"Stop {place_id or ''} arrives before the previous stop and travel time allow.")
			elif leave <= arrive:
				errors.append(f"Stop {place_id or ''} must leave after it arrives.")
			if leave is not None:
				previous_leave = leave

	for place in budget_summary.get("included_places") or []:
		if place.get("priority") == "must_visit":
			place_id = str(place.get("place_id") or place.get("id") or "")
			if place_id and place_id not in stops_by_id:
				errors.append(f"Required must-visit place {place_id} is missing from the plan.")

	valid = not errors
	return {
		"plan_valid": valid,
		"validation_errors": errors,
		"agent_results": {
			"validation": {
				"status": "success" if valid else "failed",
				**({"error": "; ".join(errors)} if errors else {}),
			},
		},
	}
