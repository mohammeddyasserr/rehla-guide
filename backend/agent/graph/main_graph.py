from langgraph.graph import StateGraph, START, END

from graph.state import RehlaState
from checkpointer import get_checkpointer
from agents.collector.agent import _collector_agent
from agents.places.agent import places_agent
from agents.budget.agent import budget_agent
from agents.scheduler.agent import scheduler_agent
from agents.validation.agent import validation_agent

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

def build_graph():

    builder = StateGraph(RehlaState)

    # Register Nodes
    builder.add_node("collector", _collector_agent)
    builder.add_node("places", places_agent)
    builder.add_node("budget", budget_agent)
    builder.add_node("scheduler", scheduler_agent)
    builder.add_node("validation", validation_agent)
    

    # Register Edges
    builder.add_edge(START, "collector")
    builder.add_conditional_edges("collector", route_after_collector, {"end": END, "places": "places"})
    builder.add_conditional_edges("places", route_after_places, {"end": END, "budget": "budget"})
    builder.add_conditional_edges("budget", route_after_budget, {"end": END, "scheduler": "scheduler"})
    builder.add_conditional_edges("scheduler", route_after_scheduler, {
        "end": END,
        "budget": "budget",
        "validation": "validation",
    })

    return builder


def create_graph(checkpointer):

    builder = build_graph()

    graph = builder.compile(
        checkpointer=checkpointer
    )

    return graph