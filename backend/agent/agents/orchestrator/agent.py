import json
import logging
from typing import Any, Literal

from pydantic import BaseModel

from agent.llm import ask


logger = logging.getLogger(__name__)


class IntentDecision(BaseModel):
    intent: Literal["plan", "rag", "end"]


_ORCHESTRATOR_SYSTEM_PROMPT = """
You are the Rehla Guide router. Classify the conversation into exactly one intent.

- 'plan': the user wants to create, change, continue, or detail a trip itinerary, or is answering a follow-up question about dates, duration, budget, places, travelers, starting point, or nationality, or is referring back to places or plans mentioned earlier.
- 'rag': the user asks general travel knowledge, history, culture, laws, or facts unrelated to building their own itinerary.
- 'end': the message is a greeting, thanks, goodbye, small talk, or needs no further action.

Use the recent messages only to resolve references such as "it", "that", "same one", and short answers. Classify the latest user message, not the older turns.

Return only JSON shaped as {"intent": "plan"}, {"intent": "rag"}, or {"intent": "end"}.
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


def _classify(messages: Any, groq_client: Any) -> str:
    if groq_client is None:
        return "plan"

    try:
        decision = ask(
            system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
            user_message=json.dumps({"recent_messages": _recent_conversation(messages)}, ensure_ascii=False),
            max_tokens=50,
            groq_client=groq_client,
            structured_output=True,
            response_model=IntentDecision,
            verbose=False,
        )
        return decision.intent
    except Exception as exc:
        logger.warning("Orchestrator classification failed (%s); defaulting to plan.", exc)
        return "plan"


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


def create_orchestrator_agent(groq_client: Any):
    def orchestrator_agent(state: dict[str, Any]) -> dict[str, Any]:
        messages = state.get("messages", [])

        # Keep the last question available to the collector so short replies
        # such as "yes", "keep", or "5" can be interpreted in context.
        previous_response = (
            state.get("response") if state.get("requires_user_input") else None
        )

        if not _latest_user_text(messages):
            reply = _generate_response(messages, groq_client)
            if reply:
                return {"workflow_type": "end", "requires_user_input": False, "response": reply}
            return {"workflow_type": "plan", "requires_user_input": False, "response": previous_response}

        if state.get("trip_requirements") and not state.get("trip_plan"):
            return {"workflow_type": "plan", "requires_user_input": False, "response": previous_response}

        intent = _classify(messages, groq_client)
        if intent == "end":
            reply = _generate_response(messages, groq_client)
            if reply:
                return {"workflow_type": "end", "requires_user_input": False, "response": reply}
            return {"workflow_type": "plan", "requires_user_input": False, "response": previous_response}
        return {"workflow_type": intent, "requires_user_input": False, "response": previous_response}

    return orchestrator_agent


__all__ = ["IntentDecision", "create_orchestrator_agent"]
