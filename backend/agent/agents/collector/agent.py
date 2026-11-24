"""Collector Agent: collect and merge trip requirements."""

from __future__ import annotations

import json
from typing import Any

from agent.llm import ask

from agent.agents.collector.prompts import COLLECTOR_SYSTEM_PROMPT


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


def _ask_json(system_prompt: str, user_message: str, groq_client: Any) -> dict[str, Any]:
    content = ask(
        system_prompt,
        user_message,
        max_tokens=700,
        groq_client=groq_client,
    )
    if not content:
        raise ValueError("The Collector Agent returned an empty response.")
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError("The Collector Agent response must be a JSON object.")
    return parsed


def _missing_requirements(requirements: dict[str, Any]) -> list[str]:
    """Deterministically identify information needed before trip planning."""
    missing: list[str] = []
    if not requirements.get("destination"):
        missing.append("destination")
    if not requirements.get("starting_point"):
        missing.append("starting_point")
    if not requirements.get("duration_days") and not (
        requirements.get("start_date") and requirements.get("end_date")
    ):
        missing.append("trip_dates_or_duration")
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


def _clarification_message(missing: list[str]) -> str:
    questions = {
        "destination": "Where would you like to go?",
        "trip_dates_or_duration": "What are your travel dates or trip duration?",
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
    agent_results = state.get("agent_results") or {}

    def failed(error: str) -> dict[str, Any]:
        result = {
            "status": "failed",
            "error": error,
        }
        return {
            "trip_requirements": requirements,
            "missing_information": _missing_requirements(requirements),
            "requires_user_input": False,
            "response": f"I couldn't collect the trip requirements: {error}",
            "agent_results": {
                **agent_results,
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
            updated = extracted.get("trip_requirements")
            if not isinstance(updated, dict):
                raise ValueError("Collector response is missing trip_requirements.")
            requirements = {
                **requirements,
                **{key: value for key, value in updated.items() if value is not None},
            }
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        return failed(str(exc))
    except Exception as exc:
        return failed(str(exc))

    missing = _missing_requirements(requirements)
    needs_input = bool(missing)
    response = (
        _clarification_message(missing)
        if needs_input
        else "Trip requirements are ready for planning."
    )
    return {
        "trip_requirements": requirements,
        "missing_information": missing,
        "requires_user_input": needs_input,
        "response": response,
        "agent_results": {
            **agent_results,
            "collector": {
                "status": "failed" if needs_input else "success",
                "missing_information": missing,
                **(
                    {"error": "Additional trip information is required."}
                    if needs_input
                    else {}
                ),
            },
        },
    }


__all__ = ["create_collector_agent"]
