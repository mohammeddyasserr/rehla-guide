from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import Any


_REQUIRED_AGENT_RESULTS = ("collector", "places", "budget", "scheduler")
_CLOCK_PATTERN = re.compile(r"^(\d{2}):(\d{2})$")


def _clock_minutes(value: Any) -> int | None:
	if not isinstance(value, str):
		return None
	match = _CLOCK_PATTERN.fullmatch(value)
	if match is None:
		return None
	hour, minute = (int(part) for part in match.groups())
	if hour > 23 or minute > 59:
		return None
	return hour * 60 + minute


def _normalized_name(value: Any) -> str:
	if value is None:
		return ""
	return "".join(character.casefold() for character in str(value) if character.isalnum())


def _decimal(value: Any) -> Decimal | None:
	if isinstance(value, bool) or value is None:
		return None
	try:
		parsed = Decimal(str(value))
		return parsed if parsed.is_finite() else None
	except (InvalidOperation, ValueError):
		return None


def _coordinates_valid(value: Any) -> tuple[bool, str | None]:
	if not isinstance(value, dict):
		return False, "hotel coordinates are missing"
	for key, minimum, maximum in (("latitude", -90, 90), ("longitude", -180, 180)):
		coordinate = _decimal(value.get(key))
		if coordinate is None:
			return False, f"hotel {key} is missing or invalid"
		if coordinate < minimum or coordinate > maximum:
			return False, f"hotel {key} is out of range"
	return True, None


def validation_agent(state: dict[str, Any]) -> dict[str, Any]:
	schedule_errors: list[str] = []
	fatal_errors: list[str] = []
	requirements = state.get("trip_requirements") or {}
	budget_summary = state.get("budget_summary") or {}
	trip_plan = state.get("trip_plan") or {}
	agent_results = state.get("agent_results") or {}
	for field_name, value in (
		("trip requirements", requirements),
		("budget summary", budget_summary),
		("trip plan", trip_plan),
		("agent results", agent_results),
	):
		if not isinstance(value, dict):
			fatal_errors.append(f"{field_name} must be an object")
	if not isinstance(requirements, dict):
		requirements = {}
	if not isinstance(budget_summary, dict):
		budget_summary = {}
	if not isinstance(trip_plan, dict):
		trip_plan = {}
	if not isinstance(agent_results, dict):
		agent_results = {}

	for agent_name in _REQUIRED_AGENT_RESULTS:
		result = agent_results.get(agent_name)
		if not isinstance(result, dict) or result.get("status") != "success":
			fatal_errors.append(f"{agent_name} agent did not complete successfully")

	duration = requirements.get("duration_days")
	if isinstance(duration, bool) or not isinstance(duration, int) or duration < 1:
		fatal_errors.append("trip duration must be a positive whole number of days")
		duration = None

	start_date_value = requirements.get("start_date")
	try:
		start_date = date.fromisoformat(str(start_date_value))
	except (TypeError, ValueError):
		start_date = None
		fatal_errors.append("trip start date must be a valid ISO date")

	days = trip_plan.get("days")
	if not isinstance(days, list):
		schedule_errors.append("trip plan must contain a days list")
		days = []
	if duration is not None and len(days) != duration:
		schedule_errors.append(f"trip plan must contain {duration} days")

	if start_date is not None:
		for index, day in enumerate(days, start=1):
			if not isinstance(day, dict):
				schedule_errors.append(f"day {index} must be an object")
				continue
			if day.get("day") != index:
				schedule_errors.append(f"day numbering must be sequential; expected day {index}")
			expected_date = (start_date + timedelta(days=index - 1)).isoformat()
			if day.get("date") != expected_date:
				schedule_errors.append(f"day {index} must have date {expected_date}")

	coordinates_ok, coordinate_error = _coordinates_valid(trip_plan.get("hotel"))
	if not coordinates_ok and coordinate_error:
		fatal_errors.append(coordinate_error)

	included_places = budget_summary.get("included_places")
	if not isinstance(included_places, list):
		fatal_errors.append("budget summary is missing its approved places")
		included_places = []
	included_by_id: dict[str, dict[str, Any]] = {}
	for place in included_places:
		if not isinstance(place, dict):
			fatal_errors.append("budget summary contains an invalid place entry")
			continue
		place_id = place.get("place_id") or place.get("id")
		if not place_id:
			fatal_errors.append("budget-approved place is missing its ID")
			continue
		place_id = str(place_id)
		if place_id in included_by_id:
			fatal_errors.append(f"budget summary contains duplicate place {place_id}")
		included_by_id[place_id] = place

	selected_places = state.get("selected_places")
	if not isinstance(selected_places, list):
		fatal_errors.append("places agent output is missing its selected places")
		selected_places = []
	selected_by_id: dict[str, dict[str, Any]] = {}
	for place in selected_places:
		if not isinstance(place, dict):
			fatal_errors.append("places agent output contains an invalid place entry")
			continue
		place_id = place.get("place_id") or place.get("id")
		if not place_id:
			fatal_errors.append("selected place is missing its ID")
			continue
		place_id = str(place_id)
		if place_id in selected_by_id:
			fatal_errors.append(f"places agent selected place {place_id} more than once")
		selected_by_id[place_id] = place

	excluded_places = budget_summary.get("excluded_places")
	if not isinstance(excluded_places, list):
		fatal_errors.append("budget summary is missing its excluded places")
		excluded_places = []
	excluded_ids: set[str] = set()
	for place in excluded_places:
		if not isinstance(place, dict):
			fatal_errors.append("budget summary contains an invalid excluded-place entry")
			continue
		place_id = place.get("place_id") or place.get("id")
		if not place_id:
			fatal_errors.append("budget-excluded place is missing its ID")
			continue
		excluded_ids.add(str(place_id))

	included_ids = set(included_by_id)
	if included_ids & excluded_ids:
		fatal_errors.append("budget summary lists a place as both included and excluded")
	accounted_ids = included_ids | excluded_ids
	for place_id in set(selected_by_id) - accounted_ids:
		fatal_errors.append(f"selected place {place_id} is missing from the budget result")
	for place_id in accounted_ids - set(selected_by_id):
		fatal_errors.append(f"budget result contains unselected place {place_id}")
	for place_id, place in selected_by_id.items():
		if place.get("priority") in ("must_visit", 3) and place_id not in included_ids:
			fatal_errors.append(f"must-visit place {place_id} was excluded by the budget agent")

	if "estimated_total_cost" in budget_summary:
		estimated_total = _decimal(budget_summary.get("estimated_total_cost"))
		place_costs = [
			_decimal(place.get("total_cost"))
			for place in included_places
			if isinstance(place, dict)
		]
		if estimated_total is None or any(cost is None for cost in place_costs):
			fatal_errors.append("budget summary contains an invalid cost")
		elif abs(sum((cost for cost in place_costs if cost is not None), Decimal("0")) - estimated_total) > Decimal("0.01"):
			fatal_errors.append("budget total does not match the costs of approved places")

	budget_value = requirements.get("budget_amount")
	budget_limit = _decimal(budget_value)
	if budget_value is not None and budget_limit is None:
		fatal_errors.append("requested budget amount is invalid")
	if budget_limit is not None and "estimated_total_cost" in budget_summary:
		estimated_total = _decimal(budget_summary.get("estimated_total_cost"))
		if estimated_total is not None and estimated_total - budget_limit > Decimal("0.01"):
			fatal_errors.append("approved places exceed the requested budget")
		summary_budget = _decimal(budget_summary.get("total_budget"))
		if summary_budget is not None and abs(summary_budget - budget_limit) > Decimal("0.01"):
			fatal_errors.append("budget summary limit does not match the requested budget")
	requested_currency = requirements.get("budget_currency")
	summary_currency = budget_summary.get("currency")
	if requested_currency and summary_currency and str(requested_currency).casefold() != str(summary_currency).casefold():
		fatal_errors.append("budget summary currency does not match the requested currency")

	requested_place_values = requirements.get("must_visit_places", [])
	if not isinstance(requested_place_values, list):
		fatal_errors.append("must-visit places must be provided as a list")
		requested_place_values = []
	requested_names = {
		_normalized_name(name)
		for name in requested_place_values
		if _normalized_name(name)
	}
	included_names = {
		_normalized_name(place.get("place_name") or place.get("name"))
		for place in included_places
		if isinstance(place, dict)
	}
	for name in requested_names - included_names:
		fatal_errors.append(f"requested must-visit place '{name}' is not in the approved places")

	stops_by_id: dict[str, int] = {}
	for day_index, day in enumerate(days, start=1):
		if not isinstance(day, dict):
			continue
		stops = day.get("stops")
		if not isinstance(stops, list):
			schedule_errors.append(f"day {day_index} must contain a stops list")
			continue
		previous_leave = 8 * 60
		last_leave: int | None = None
		for stop_index, stop in enumerate(stops, start=1):
			if not isinstance(stop, dict):
				schedule_errors.append(f"day {day_index} stop {stop_index} must be an object")
				continue
			place_id = stop.get("place_id")
			if not place_id:
				schedule_errors.append(f"day {day_index} stop {stop_index} is missing its place ID")
				continue
			place_id = str(place_id)
			stops_by_id[place_id] = stops_by_id.get(place_id, 0) + 1
			if place_id not in included_by_id:
				schedule_errors.append(f"scheduled place {place_id} is not budget-approved")

			arrive = _clock_minutes(stop.get("arrive"))
			leave = _clock_minutes(stop.get("leave"))
			travel = stop.get("travel_from_prev_min")
			if isinstance(travel, bool) or not isinstance(travel, int) or travel < 0:
				schedule_errors.append(f"day {day_index} stop {place_id} has invalid travel time")
				travel = 0
			if arrive is None or leave is None:
				schedule_errors.append(f"day {day_index} stop {place_id} has an invalid time")
				continue
			if leave <= arrive:
				schedule_errors.append(f"day {day_index} stop {place_id} must leave after it arrives")
			if arrive < previous_leave + travel:
				schedule_errors.append(f"day {day_index} stop {place_id} arrives before the previous stop and travel time allow")
			previous_leave = leave
			last_leave = leave

		back_at_hotel = _clock_minutes(day.get("back_at_hotel"))
		if stops and back_at_hotel is None:
			schedule_errors.append(f"day {day_index} has an invalid return-to-hotel time")
		elif stops and last_leave is not None and back_at_hotel is not None and back_at_hotel < last_leave:
			schedule_errors.append(f"day {day_index} returns to the hotel before the last stop ends")

	for place_id, count in stops_by_id.items():
		if count > 1:
			schedule_errors.append(f"place {place_id} is duplicated in the trip plan")

	must_visit_ids = {
		place_id
		for place_id, place in included_by_id.items()
		if place.get("priority") in ("must_visit", 3)
	}
	for place_id in must_visit_ids - stops_by_id.keys():
		schedule_errors.append(f"must-visit place {place_id} is missing from the trip plan")

	validation_errors = fatal_errors + schedule_errors
	validation_retries = max(0, int(state.get("validation_retries") or 0))
	retry_scheduler = bool(schedule_errors) and not fatal_errors and validation_retries < 1
	requires_user_input = bool(validation_errors) and not retry_scheduler
	response = None
	if requires_user_input:
		response = "I couldn't validate the trip plan: " + "; ".join(validation_errors) + ". Please update the trip details or ask me to try again."

	return {
		"plan_valid": not validation_errors,
		"validation_errors": validation_errors,
		"requires_user_input": requires_user_input,
		"retry_scheduler": retry_scheduler,
		"validation_retries": validation_retries + 1 if retry_scheduler else validation_retries,
		"response": response,
		"agent_results": {
			"validation": {
				"status": "success" if not validation_errors else "retrying" if retry_scheduler else "needs_user_input",
				"errors": validation_errors,
			}
		},
	}
