from langgraph.graph import StateGraph, START, END

from .state import RehlaState
from ..agents.orchestrator.agent import create_orchestrator_agent
from ..agents.collector.agent import create_collector_agent
from ..agents.rag.rag import create_rag_agent
from ..agents.places.agent import places_agent
from ..agents.budget.agent import budget_agent
from ..agents.scheduler.agent import scheduler_agent
from ..agents.validation.agent import validation_agent

def route_after_orchestrator(state: RehlaState) -> str:
    workflow_type = state.get("workflow_type")
    if workflow_type == "rag":
        return "rag"
    if workflow_type == "end":
        return "end"
    return "collector"


def route_after_collector(state: RehlaState) -> str:
    if state.get("requires_user_input"):
        return "end"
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
    builder.add_node("collector", create_collector_agent(groq_client))
    builder.add_node("places", places_agent)
    builder.add_node("budget", budget_agent)
    builder.add_node("scheduler", scheduler_agent)
    builder.add_node("validation", lambda state: validation_agent(state, groq_client))
    

    # Register Edges
    builder.add_edge(START, "orchestrator")
    builder.add_conditional_edges("orchestrator", route_after_orchestrator, {
        "collector": "collector",
        "rag": "rag",
        "end": END,
    })
    builder.add_edge("rag", END)
    builder.add_conditional_edges("collector", route_after_collector, {"end": END, "places": "places"})
    builder.add_conditional_edges("places", route_after_places, {"end": END, "budget": "budget"})
    builder.add_conditional_edges("budget", route_after_budget, {"end": END, "scheduler": "scheduler"})
    builder.add_conditional_edges("scheduler", route_after_scheduler, {
        "end": END,
        "budget": "budget",
        "validation": "validation",
    })
    builder.add_conditional_edges("validation", route_after_validation, {
        "end": END,
        "scheduler": "scheduler",
    })

    return builder


def create_graph(checkpointer, groq_client=None, embedder=None):

    builder = build_graph(groq_client, embedder)

    graph = builder.compile(
        checkpointer=checkpointer
    )

    return graph