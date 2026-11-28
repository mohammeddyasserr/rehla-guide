import json
import logging
from typing import Any, Literal

from pydantic import BaseModel

from agent.agents.collector.agent import TripRequirements
from agent.agents.collector.prompts import TRIP_EXTRACTION_RULES
from agent.agents.revision.agent import (
    current_plan_place_names,
    has_revisable_plan,
    match_option,
    restore_interrupted_revision,
)
from agent.i18n import join_choices, llm_language_instruction, resolve_language, state_language, t
from agent.tools.places_tools import normalize_name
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
    clarification_answer: str | None = None


_ORCHESTRATOR_SYSTEM_PROMPT = f"""
You are the Rehla Guide router. Interpret the latest user message once and return:
- `intent`: exactly one overall intent;
- `trip_updates`: trip requirement values the message explicitly provides;
- `itinerary_edits`: specific places to add to or remove from an existing plan;
- `knowledge_question`: a separate travel-knowledge question, if any;
- `clarification_question`: one short question when a requested plan change is ambiguous or unsupported;
- `clarification_answer`: the part of the message that answers `pending_clarification`, if any.

Pending clarification: when `pending_clarification` is present, the assistant asked that planning question last and is waiting for the answer. A short reply is usually that answer, even if it looks like a topic on its own: a fragment of one of the offered `options` (for example "Egyptian Civilization" for "National Museum of Egyptian Civilization"), an option number, "yes"/"keep", or a missing detail. Then set `clarification_answer` to the selected option exactly as written in `options` when you can tell which one is meant (also when the user answers in Arabic), otherwise to the user's answering words; use intent 'plan', and never put the answer or a fragment of an option in `knowledge_question`. If the same message also asks a separate factual question, still answer the clarification this way and put only that separate question in `knowledge_question`. Use null for `clarification_answer` when the message does not answer the pending question.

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

Language: the user may write in English or Arabic. Write `clarification_question` in the language given by `response_language` ('ar' = Modern Standard Arabic, 'en' = English). Always return `trip_updates` and `itinerary_edits` values in the formats above whatever the user's language: city and place names as commonly written in English (for example "القاهرة" → "Cairo"), Western digits, ISO dates, `egyptian`/`foreigner`, and ISO currency codes (for example "جنيه" → "EGP").

Return only JSON with the keys `intent`, `trip_updates`, `itinerary_edits`, `knowledge_question`, `clarification_question`, and `clarification_answer`.
""".strip()

_RESPONSE_SYSTEM_PROMPT = """
You are Rehla Guide. Write the short reply to send to the user when no trip planning or knowledge retrieval is needed.
Use the recent messages to understand the greeting, thanks, goodbye, or small talk you are replying to.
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
        "response_language": state_language(state),
    }
    previous = state.get("response")
    if previous:
        context["previous_assistant_message"] = previous
    if has_revisable_plan(state):
        context["current_plan"] = {"places": current_plan_place_names(state)}
    pending = state.get("pending_clarification")
    if isinstance(pending, dict):
        context["pending_clarification"] = {
            "question": pending.get("question") or previous,
            "kind": pending.get("kind"),
            "options": [
                name for request in pending.get("requests") or [] for name in request.get("options") or []
            ],
        }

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


def _generate_response(messages: Any, groq_client: Any, lang: str = "en") -> str | None:
    if groq_client is None:
        return None

    try:
        reply = ask(
            system_prompt=_RESPONSE_SYSTEM_PROMPT + "\n" + llm_language_instruction(lang),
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
    result: dict[str, Any] = {}
    if workflow_type in ("plan", "revise"):
        # Planning consumes the pending question; a stage that asks again
        # records a fresh one. RAG, small talk, and "clarify" turns keep it.
        result["pending_clarification"] = None
    if workflow_type == "clarify":
        result["requires_user_input"] = True
    return {
        "workflow_type": workflow_type,
        "trip_updates": trip_updates or {},
        "itinerary_edits": itinerary_edits or {},
        "knowledge_question": knowledge_question,
        "knowledge_answer": None,
        "clarification_prompt": clarification_prompt,
        "requires_user_input": False,
        "response": response,
        **result,
    }


def _strip(text: Any) -> str:
    return normalize_name(str(text or "")).strip(" .!?,;:'\"؟،")


def _separate_question(question: str | None, fragments: list[str]) -> str | None:
    """Drop a 'knowledge question' that is really the clarification answer."""
    normalized = _strip(question)
    if not normalized:
        return None
    for fragment in fragments:
        candidate = _strip(fragment)
        if candidate and (normalized == candidate or normalized in candidate):
            return None
    return question


def _resolve_pending(
    state: dict[str, Any],
    decision: OrchestratorDecision | None,
    latest_text: str,
) -> dict[str, Any] | None:
    """Resolve the latest message against the pending planning question.

    Returns None when the message does not answer it (normal routing applies),
    {"ask": question} when the answer is ambiguous, or the planning updates the
    answer implies. Option matching is deterministic, so it does not depend on
    the LLM classifying a short fragment correctly.
    """
    pending = state.get("pending_clarification")
    if not isinstance(pending, dict):
        return None
    answer = ((decision.clarification_answer if decision is not None else None) or "").strip() or None
    requests = [request for request in pending.get("requests") or [] if request.get("options")]

    if pending.get("kind") != "choice" or not requests:
        # Free-form details or confirmations: rely on the LLM's explicit
        # `clarification_answer` (its trip updates carry the values).
        return {"fragments": [answer, latest_text]} if answer else None

    options = [name for request in requests for name in request["options"]]
    fragments = [answer, latest_text, *options]
    chosen: list[str] = []
    unanswered: list[str] = []
    ambiguous: list[str] = []
    for request in requests:
        match = (
            match_option(answer, request["options"])
            if answer
            # Without the LLM's answer, only a fragment of an option counts.
            else match_option(latest_text, request["options"], fragment_only=True)
        )
        if isinstance(match, str):
            chosen.append(match)
        else:
            unanswered.append(request["requested_name"])
            ambiguous.extend(match or [])

    lang = state_language(state)
    if not chosen:
        if ambiguous:
            return {
                "fragments": fragments,
                "ask": t(lang, "choice_which", options=join_choices(lang, list(dict.fromkeys(ambiguous)))),
            }
        if answer:
            # The user meant to answer but matched no option: ask again.
            return {"fragments": fragments, "ask": pending.get("question") or state.get("response")}
        return None

    if pending.get("target") == "remove_places":
        return {"fragments": fragments, "itinerary_edits": {"remove_places": chosen}}

    # Add the chosen places; re-add unanswered requests so they are asked again.
    must_visit = list((state.get("trip_requirements") or {}).get("must_visit_places") or [])
    for name in [*chosen, *unanswered]:
        if all(_strip(name) != _strip(existing) for existing in must_visit):
            must_visit.append(name)
    return {"fragments": fragments, "trip_updates": {"must_visit_places": must_visit}}


def create_orchestrator_agent(groq_client: Any):
    def orchestrator_agent(state: dict[str, Any]) -> dict[str, Any]:
        # A revision interrupted by an unexpected crash must not leave a
        # half-updated plan behind: restore its snapshot before this turn.
        recovered = restore_interrupted_revision(state)
        # One reply language per turn: the latest message's, else the
        # conversation's (so "نعم" or "5" keep Arabic), else English.
        lang = resolve_language(
            _latest_user_text(state.get("messages", [])),
            state.get("response_language"),
        )
        state = {**state, **recovered, "response_language": lang}
        return {**recovered, **_route_turn(state, groq_client), "response_language": lang}

    return orchestrator_agent


def _route_turn(state: dict[str, Any], groq_client: Any) -> dict[str, Any]:
    messages = state.get("messages", [])
    latest_text = _latest_user_text(messages)

    if not latest_text:
        reply = _generate_response(messages, groq_client, state_language(state))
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

    # A reply to the pending planning question continues planning; only a
    # separate factual question may go to RAG.
    resolution = _resolve_pending(state, decision, latest_text)
    if resolution is not None:
        question = _separate_question(question, resolution["fragments"])
        if "ask" in resolution:
            return _turn_result("clarify", knowledge_question=question, clarification_prompt=resolution["ask"])
        intent = "plan"
        clarification = None  # the pending question was answered
        trip_updates = {**trip_updates, **resolution.get("trip_updates", {})}
        for key, names in resolution.get("itinerary_edits", {}).items():
            edits[key] = list(dict.fromkeys([*edits.get(key, []), *names]))

    if edits:
        intent = "plan"

    # Changing an existing plan is a revision, not a new trip.
    if has_revisable_plan(state) and (intent == "plan" or clarification):
        if clarification:
            # Ambiguous or unsupported change: ask, and change nothing.
            return _turn_result("revise", knowledge_question=question, clarification_prompt=clarification)
        return _turn_result("revise", trip_updates, question, itinerary_edits=edits)

    if intent == "end":
        reply = _generate_response(messages, groq_client, state_language(state))
        if reply:
            return _turn_result("end", response=reply)
        return _turn_result("plan")
    return _turn_result(intent, trip_updates, question)


__all__ = ["ItineraryEdits", "OrchestratorDecision", "create_orchestrator_agent"]
