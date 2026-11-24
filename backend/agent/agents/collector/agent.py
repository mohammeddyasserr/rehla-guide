"""Collector Agent: collect and merge trip requirements."""

from __future__ import annotations

import json
import math
from typing import Any

from agent.llm import ask
from agent.tools.maps_tools import geocode_location

from agent.agents.collector.prompts import COLLECTOR_SYSTEM_PROMPT

from pydantic import BaseModel


class TripRequirements(BaseModel):
    destination: str | None = None
    start_date: str | None = None
    duration_days: int | None = None
    traveler_count: int | None = None
    children_count: int | None = None
    interests: list[str] | None = None
    must_visit_places: list[str] | None = None
    budget_amount: float | None = None
    budget_currency: str | None = None
    starting_point: str | None = None
    nationality: str | None = None


class CollectorResponse(BaseModel):
    trip_requirements: TripRequirements


def _message_text(messages: list[Any]) -> str:
    """Return the latest user message from LangChain or API-style messages."""
    for message in reversed(messages):
        if isinstance(message, dict):
            role = message.get("role") or message.get("type")
            content = message.get("content", "")
        else:
            role = getattr(message, "type", None)
            if role is None:
                role = getattr(message, "role", None)
            content = getattr(message, "content", "")
        if role in ("user", "human"):
            return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return ""


def _ask_json(system_prompt: str, user_message: str, groq_client: Any) -> CollectorResponse:
    return ask(
        system_prompt,
        user_message,
        max_tokens=700,
        groq_client=groq_client,
        structured_output=True,
        response_model=CollectorResponse,
    )


def _missing_requirements(requirements: dict[str, Any]) -> list[str]:
    """Deterministically identify information needed before trip planning."""
    missing: list[str] = []
    if not requirements.get("destination"):
        missing.append("destination")
    if not requirements.get("starting_point"):
        missing.append("starting_point")
    if not requirements.get("duration_days") :
        missing.append("duration_days")
    if not requirements.get("start_date"):
        missing.append("start_date")

    for field in (
        "traveler_count",
        "children_count",
        "nationality",
        "interests",
        "budget_amount",
        "budget_currency",
    ):
        value = requirements.get(field)
        if value is None or value == "" or value == []:
            missing.append(field)
    return missing


def _validate_requirements(requirements: dict[str, Any]) -> list[str]:
    """Return deterministic validation errors for provided numeric requirements."""
    errors: list[str] = []
    budget = requirements.get("budget_amount")
    if budget is not None:
        if isinstance(budget, bool) or not isinstance(budget, (int, float)):
            errors.append("budget_amount must be a number")
        elif isinstance(budget, float) and not math.isfinite(budget):
            errors.append("budget_amount must be a finite number")
        elif budget < 0:
            errors.append("budget_amount cannot be negative")

    travelers = requirements.get("traveler_count")
    travelers_valid = isinstance(travelers, int) and not isinstance(travelers, bool)
    if travelers is not None:
        if not travelers_valid:
            errors.append("traveler_count must be a whole number")
        elif travelers < 1:
            errors.append("traveler_count must be at least 1")

    children = requirements.get("children_count")
    children_valid = isinstance(children, int) and not isinstance(children, bool)
    if children is not None:
        if not children_valid:
            errors.append("children_count must be a whole number")
        elif children < 0:
            errors.append("children_count cannot be negative")

    if travelers_valid and children_valid and children > travelers:
        errors.append("children_count cannot exceed traveler_count")

    return errors


def _clarification_message(missing: list[str]) -> str:
    questions = {
        "destination": "Where would you like to go?",
        "duration_days": "How many days will your trip last?",
        "start_date": "When will your trip start?",
        "traveler_count": "How many people are traveling?",
        "children_count": "How many children are traveling?",
        "nationality": "What is the travelers' nationality?",
        "interests": "What are you interested in seeing or doing?",
        "budget_amount": "What is your approximate budget?",
        "budget_currency": "Which currency should I use for the budget?",
        "starting_point": "Where would you like to start your trip from?",
    }
    return " ".join(questions[field] for field in missing)


def create_collector_agent(groq_client: Any):
    """Bind the Collector Agent to the application's already configured client.

    `backend.agent.llm.ask` owns model invocation; this factory only receives
    the client configured by the service/graph composition layer.
    """
    def collector_agent(state: dict[str, Any]) -> dict[str, Any]:
        return _collector_agent(state, groq_client)

    return collector_agent


def _collector_agent(state: dict[str, Any], groq_client: Any) -> dict[str, Any]:
    """Extract trip requirements and ask for required details that are missing.

    The node returns `requires_user_input=True` and a clarification response
    while required details are missing. Existing requirements are included on
    every turn so LangGraph can resume this node after the user replies.
    """
    messages = state.get("messages", [])
    latest_message = _message_text(messages)
    requirements = state.get("trip_requirements") or {}
    def failed(error: str) -> dict[str, Any]:
        result = {
            "status": "failed",
            "error": error,
        }
        return {
            "trip_requirements": requirements,
            "missing_information": _missing_requirements(requirements),
            "requires_user_input": True,
            "response": f"I couldn't process those trip details. Please try sending them again.{error}",
            "agent_results": {
                "collector": result,
            },
        }

    if groq_client is None:
        return failed("A Groq client was not provided.")

    try:
        if latest_message:
            extracted = _ask_json(
                COLLECTOR_SYSTEM_PROMPT,
                json.dumps(
                    {"existing_requirements": requirements, "latest_user_message": latest_message},
                    ensure_ascii=False,
                ),
                groq_client,
            )
            updated = extracted.trip_requirements.model_dump(exclude_none=True)
            requirements = {
                **requirements,
                **updated,
            }
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        return failed(str(exc))
    except Exception as exc:
        return failed(str(exc))

    starting_point = requirements.get("starting_point")
    if isinstance(starting_point, str) and starting_point.strip():
        try:
            resolved = geocode_location(
                starting_point.strip(),
                context=requirements.get("destination"),
            )
            requirements["starting_point"] = resolved
        except (ValueError, RuntimeError) as exc:
            missing = _missing_requirements(requirements)
            return {
                "trip_requirements": requirements,
                "missing_information": missing,
                "requires_user_input": True,
                "response": str(exc) + " Please provide a clearer starting address or place name.",
                "agent_results": {
                    "collector": {
                        "status": "failed",
                        "error": str(exc),
                    }
                },
            }

    missing = _missing_requirements(requirements)
    validation_errors = _validate_requirements(requirements)
    needs_input = bool(missing or validation_errors)
    responses: list[str] = []
    if validation_errors:
        responses.append(
            "Please correct these trip details: " + "; ".join(validation_errors) + "."
        )
    if missing:
        responses.append(_clarification_message(missing))
    response = " ".join(responses) if responses else None
    result_errors: list[str] = []
    if missing:
        result_errors.append(f"Additional trip information is required: {missing}.")
    if validation_errors:
        result_errors.append(f"Invalid trip information: {validation_errors}.")

    return {
        "trip_requirements": requirements,
        "missing_information": missing,
        "requires_user_input": needs_input,
        "response": response,
        "agent_results": {
            "collector": {
                "status": "failed" if needs_input else "success",
                **({"error": " ".join(result_errors)} if needs_input else {}),
            },
        },
    }


__all__ = ["create_collector_agent"]
