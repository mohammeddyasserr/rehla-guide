import json
import logging
from typing import Any, Literal

from pydantic import BaseModel

from agent.agents.collector.agent import TripRequirements
from agent.agents.collector.prompts import TRIP_EXTRACTION_RULES
from agent.agents.revision.agent import (
    current_plan_place_names,
    has_revisable_plan,
    restore_interrupted_revision,
)
from agent.llm import ask


logger = logging.getLogger(__name__)


class ItineraryEdits(BaseModel):
    add_places: list[str] | None = None
    remove_places: list[str] | None = None


class OrchestratorDecision(BaseModel):
    intent: Literal["plan", "rag", "end"]
    trip_updates: TripRequirements
    itinerary_edits: ItineraryEdits = ItineraryEdits()
    knowledge_question: str | None = None
    clarification_question: str | None = None


_ORCHESTRATOR_SYSTEM_PROMPT = f"""
You are the Rehla Guide router. Interpret the latest user message once and return:
- `intent`: exactly one overall intent;
- `trip_updates`: trip requirement values the message explicitly provides;
- `itinerary_edits`: specific places to add to or remove from an existing plan;
- `knowledge_question`: a separate travel-knowledge question, if any;
- `clarification_question`: one short question when a requested plan change is ambiguous or unsupported.

Intents:
- 'plan': the user wants to create, change, continue, or detail a trip itinerary, or is answering a follow-up question about dates, duration, budget, places, travelers, starting point, or nationality, or is referring back to places or plans mentioned earlier.
- 'rag': the user only asks general travel knowledge, history, culture, laws, visas, or facts, without providing or changing trip details.
- 'end': the message is a greeting, thanks, goodbye, small talk, or needs no further action.

A message can both provide trip details and ask a knowledge question, for example "I'm traveling in March. Also, do I need a visa?". Then use intent 'plan', put the trip details in `trip_updates`, and put the question in `knowledge_question`.

`knowledge_question` must be a standalone question without the trip details (for example "Do I need a visa to travel to Egypt?"). Use null when there is no knowledge question. Questions about the user's own itinerary are not knowledge questions.

Use the recent messages, `previous_assistant_message`, `existing_requirements`, and `missing_trip_information` only to resolve references and short answers. Interpret the latest user message, not the older turns.

{TRIP_EXTRACTION_RULES}

Plan revisions: when `current_plan` is present, the user already has a generated plan. A request to change it is a revision of that plan (intent 'plan'), not a new trip:
- Put changed requirements (dates, duration, budget, travelers, interests, starting point) in `trip_updates`.
- Put specific places to add or remove in `itinerary_edits.add_places` / `itinerary_edits.remove_places`, using the names from `current_plan.places` when removing. Do not also put them in `must_visit_places`.
- If the change is ambiguous (for example "make it cheaper" without an amount, "change the dates" without a new exact date, "remove the museum" when several places could match) or unsupported (for example booking hotels or transport, or setting exact visit times), set `clarification_question` to one short question and leave `trip_updates` and `itinerary_edits` empty.
- Never calculate costs, choose which places to drop for budget, schedule visits, or judge whether the plan is valid; the planner does that.
Use null for `itinerary_edits` lists and `clarification_question` when not needed.

Return only JSON with the keys `intent`, `trip_updates`, `itinerary_edits`, `knowledge_question`, and `clarification_question`.
""".strip()

_RESPONSE_SYSTEM_PROMPT = """
You are Rehla Guide. Write the short reply to send to the user when no trip planning or knowledge retrieval is needed.
Use the recent messages to understand the greeting, thanks, goodbye, or small talk you are replying to. Answer in the same language as the user.
Return only the reply text, without JSON, markdown, or explanations.
""".strip()

_RECENT_MESSAGE_LIMIT = 6


def _message_text(message: Any) -> str:
    if hasattr(message, "content"):
        return str(message.content)
    if isinstance(message, dict):
        return str(message.get("content", ""))
    return str(message)


def _message_role(message: Any) -> str:
    if hasattr(message, "type"):
        return str(message.type).casefold()
    if isinstance(message, dict):
        return str(message.get("role", "")).casefold()
    return ""


def _normalized_role(message: Any) -> str:
    role = _message_role(message)
    if role in ("human", "user"):
        return "user"
    if role in ("ai", "assistant", "system"):
        return "assistant"
    return "unknown"


def _latest_user_text(messages: Any) -> str:
    for message in reversed(list(messages or [])):
        if _message_role(message) not in ("user", "human"):
            continue
        text = _message_text(message).strip()
        if text:
            return text
    return ""


def _recent_conversation(messages: Any) -> list[dict[str, str]]:
    recent = []
    for message in list(messages or [])[-_RECENT_MESSAGE_LIMIT:]:
        text = _message_text(message).strip()
        if text:
            recent.append({"role": _normalized_role(message), "content": text})
    return recent


def _requirements_for_llm(requirements: Any) -> dict[str, Any]:
    """The LLM schema expects strings; never feed it resolved coordinates."""
    llm_requirements = dict(requirements or {})
    saved_start = llm_requirements.get("starting_point")
    if isinstance(saved_start, dict):
        llm_requirements["starting_point"] = (
            saved_start.get("name") or saved_start.get("display_name")
        )
    return llm_requirements


def _interpret(state: dict[str, Any], groq_client: Any) -> OrchestratorDecision | None:
    if groq_client is None:
        return None

    context: dict[str, Any] = {
        "recent_messages": _recent_conversation(state.get("messages", [])),
        "existing_requirements": _requirements_for_llm(state.get("trip_requirements")),
        "missing_trip_information": list(state.get("missing_information") or []),
    }
    previous = state.get("response")
    if previous:
        context["previous_assistant_message"] = previous
    if has_revisable_plan(state):
        context["current_plan"] = {"places": current_plan_place_names(state)}

    try:
        return ask(
            system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
            user_message=json.dumps(context, ensure_ascii=False, default=str),
            max_tokens=800,
            groq_client=groq_client,
            structured_output=True,
            response_model=OrchestratorDecision,
            verbose=False,
        )
    except Exception as exc:
        logger.warning("Orchestrator interpretation failed (%s); defaulting to plan.", exc)
        return None


def _normalize_decision(
    decision: OrchestratorDecision | None,
    latest_text: str,
) -> tuple[str, dict[str, Any], str | None]:
    """Deterministically reconcile intent, trip updates, and knowledge question."""
    if decision is None:
        return "plan", {}, None

    intent = decision.intent
    trip_updates = decision.trip_updates.model_dump(exclude_none=True)
    question = (decision.knowledge_question or "").strip() or None

    if trip_updates:
        intent = "plan"
    if intent == "rag" and question is None:
        question = latest_text
    if intent == "end":
        question = None
    return intent, trip_updates, question


def _itinerary_edits(decision: OrchestratorDecision | None) -> dict[str, list[str]]:
    """Keep only non-empty, stripped place names for each edit kind."""
    if decision is None:
        return {}
    edits: dict[str, list[str]] = {}
    for key, names in decision.itinerary_edits.model_dump().items():
        cleaned = [str(name).strip() for name in names or [] if str(name).strip()]
        if cleaned:
            edits[key] = cleaned
    return edits


def _generate_response(messages: Any, groq_client: Any) -> str | None:
    if groq_client is None:
        return None

    try:
        reply = ask(
            system_prompt=_RESPONSE_SYSTEM_PROMPT,
            user_message=json.dumps({"recent_messages": _recent_conversation(messages)}, ensure_ascii=False),
            max_tokens=200,
            groq_client=groq_client,
            verbose=False,
        )
        if isinstance(reply, str) and reply.strip():
            return reply.strip()
    except Exception as exc:
        logger.warning("Orchestrator response generation failed (%s).", exc)
    return None


def _turn_result(
    workflow_type: str,
    trip_updates: dict[str, Any] | None = None,
    knowledge_question: str | None = None,
    response: str | None = None,
    itinerary_edits: dict[str, list[str]] | None = None,
    clarification_prompt: str | None = None,
) -> dict[str, Any]:
    """Return the routing decision and reset every per-turn output."""
    return {
        "workflow_type": workflow_type,
        "trip_updates": trip_updates or {},
        "itinerary_edits": itinerary_edits or {},
        "knowledge_question": knowledge_question,
        "knowledge_answer": None,
        "clarification_prompt": clarification_prompt,
        "requires_user_input": False,
        "response": response,
    }


def create_orchestrator_agent(groq_client: Any):
    def orchestrator_agent(state: dict[str, Any]) -> dict[str, Any]:
        # A revision interrupted by an unexpected crash must not leave a
        # half-updated plan behind: restore its snapshot before this turn.
        recovered = restore_interrupted_revision(state)
        state = {**state, **recovered}
        return {**recovered, **_route_turn(state, groq_client)}

    return orchestrator_agent


def _route_turn(state: dict[str, Any], groq_client: Any) -> dict[str, Any]:
    messages = state.get("messages", [])
    latest_text = _latest_user_text(messages)

    if not latest_text:
        reply = _generate_response(messages, groq_client)
        if reply:
            return _turn_result("end", response=reply)
        return _turn_result("plan")

    decision = _interpret(state, groq_client)
    intent, trip_updates, question = _normalize_decision(decision, latest_text)
    edits = _itinerary_edits(decision)
    clarification = (
        (decision.clarification_question or "").strip() or None
        if decision is not None
        else None
    )
    if edits:
        intent = "plan"

    # Changing an existing plan is a revision, not a new trip.
    if has_revisable_plan(state) and (intent == "plan" or clarification):
        if clarification:
            # Ambiguous or unsupported change: ask, and change nothing.
            return _turn_result("revise", knowledge_question=question, clarification_prompt=clarification)
        return _turn_result("revise", trip_updates, question, itinerary_edits=edits)

    if intent == "end":
        reply = _generate_response(messages, groq_client)
        if reply:
            return _turn_result("end", response=reply)
        return _turn_result("plan")
    return _turn_result(intent, trip_updates, question)


__all__ = ["ItineraryEdits", "OrchestratorDecision", "create_orchestrator_agent"]
