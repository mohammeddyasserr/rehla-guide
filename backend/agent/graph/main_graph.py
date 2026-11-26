import logging

from langgraph.graph import StateGraph, START, END

from .state import RehlaState
from ..agents.orchestrator.agent import create_orchestrator_agent
from ..agents.collector.agent import create_collector_agent
from ..agents.rag.rag import create_rag_agent
from ..agents.places.agent import places_agent
from ..agents.budget.agent import budget_agent
from ..agents.scheduler.agent import scheduler_agent
from ..agents.validation.agent import validation_agent
from ..agents.revision.agent import finalize_revision, revision_agent
from ..i18n import state_language, t


logger = logging.getLogger(__name__)


def compose_response(state: RehlaState) -> dict:
    """Deterministically combine this turn's outputs into the final response.

    Order: knowledge answer, collector clarification, then any response written
    by the planning stages (or the small-talk reply). No LLM call.
    """
    parts: list[str] = []
    for value in (
        state.get("knowledge_answer"),
        state.get("clarification_prompt"),
        state.get("response"),
    ):
        text = value.strip() if isinstance(value, str) else ""
        if text and text not in parts:
            parts.append(text)
    return {"response": "\n\n".join(parts) or None}


def compose_node(state: RehlaState) -> dict:
    """Finish an active plan revision (keep or roll back), then compose."""
    revision_result = finalize_revision(state)
    composed = compose_response({**state, **revision_result})
    result = {**revision_result, **composed}
    if composed.get("response"):
        # Keep the assistant's reply in the conversation so the next turn can
        # read short answers ("Egyptian Civilization", "2") in context.
        result["messages"] = [{"role": "assistant", "content": composed["response"]}]
    return result


def guard_revision(name, node):
    """During a revision, turn an unexpected stage error into a failed stage.

    The composer then restores the previous plan instead of the graph
    stopping with a half-updated state. Outside revisions errors propagate
    exactly as before.
    """
    def guarded(state):
        try:
            return node(state)
        except Exception as exc:
            if not state.get("revision"):
                raise
            logger.exception("Revision failed in the %s stage", name)
            return {
                "requires_user_input": True,
                "response": t(state_language(state), "revision_error"),
                "agent_results": {name: {"status": "error", "error": str(exc)}},
            }

    return guarded


def route_after_orchestrator(state: RehlaState) -> str:
    if state.get("workflow_type") == "end":
        return "end"
    if state.get("knowledge_question"):
        return "rag"
    if state.get("workflow_type") == "clarify":
        # Ambiguous answer to a pending question: just ask the focused question.
        return "end"
    return _planning_entry(state)


def _planning_entry(state: RehlaState) -> str:
    return "revision" if state.get("workflow_type") == "revise" else "collector"


def route_after_rag(state: RehlaState) -> str:
    if state.get("workflow_type") in ("plan", "revise"):
        return _planning_entry(state)
    return "end"


def route_after_revision(state: RehlaState) -> str:
    # No active revision means a clarification was needed; nothing changes.
    return "collector" if state.get("revision") else "end"


def route_after_collector(state: RehlaState) -> str:
    if state.get("requires_user_input"):
        return "end"
    revision = state.get("revision")
    if revision:
        # Rerun only from the earliest stage the change affects.
        return revision["start"]
    return "places"

def route_after_places(state: RehlaState) -> str:
    if state.get("requires_user_input"):
        return "end"
    return "budget"

def route_after_budget(state: RehlaState) -> str:
    if state.get("requires_user_input"):
        return "end"
    return "scheduler"

def route_after_scheduler(state: RehlaState) -> str:
    if state.get("requires_user_input"):
        return "end"
    if state.get("retry_budget"):
        return "budget"
    return "validation"

def route_after_validation(state: RehlaState) -> str:
    if state.get("requires_user_input"):
        return "end"
    if state.get("retry_scheduler"):
        return "scheduler"
    return "end"

def build_graph(groq_client=None, embedder=None):

    builder = StateGraph(RehlaState)

    # Register Nodes
    builder.add_node("orchestrator", create_orchestrator_agent(groq_client))
    builder.add_node("rag", create_rag_agent(groq_client, embedder))
    builder.add_node("revision", revision_agent)
    builder.add_node("collector", guard_revision("collector", create_collector_agent(groq_client)))
    builder.add_node("places", guard_revision("places", places_agent))
    builder.add_node("budget", guard_revision("budget", budget_agent))
    builder.add_node("scheduler", guard_revision("scheduler", scheduler_agent))
    builder.add_node("validation", guard_revision("validation", lambda state: validation_agent(state, groq_client)))
    builder.add_node("compose", compose_node)

    # Register Edges: every path finishes through the response composer.
    builder.add_edge(START, "orchestrator")
    builder.add_conditional_edges("orchestrator", route_after_orchestrator, {
        "collector": "collector",
        "revision": "revision",
        "rag": "rag",
        "end": "compose",
    })
    builder.add_conditional_edges("rag", route_after_rag, {
        "collector": "collector",
        "revision": "revision",
        "end": "compose",
    })
    builder.add_conditional_edges("revision", route_after_revision, {
        "collector": "collector",
        "end": "compose",
    })
    builder.add_conditional_edges("collector", route_after_collector, {
        "end": "compose",
        "places": "places",
        "budget": "budget",
        "scheduler": "scheduler",
    })
    builder.add_conditional_edges("places", route_after_places, {"end": "compose", "budget": "budget"})
    builder.add_conditional_edges("budget", route_after_budget, {"end": "compose", "scheduler": "scheduler"})
    builder.add_conditional_edges("scheduler", route_after_scheduler, {
        "end": "compose",
        "budget": "budget",
        "validation": "validation",
    })
    builder.add_conditional_edges("validation", route_after_validation, {
        "end": "compose",
        "scheduler": "scheduler",
    })
    builder.add_edge("compose", END)

    return builder


def create_graph(checkpointer, groq_client=None, embedder=None):

    builder = build_graph(groq_client, embedder)

    graph = builder.compile(
        checkpointer=checkpointer
    )

    return graph