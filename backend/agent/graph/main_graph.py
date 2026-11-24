from langgraph.graph import StateGraph, START, END

from graph.state import RehlaState
from checkpointer import get_checkpointer


def build_graph():

    builder = StateGraph(RehlaState)

    # Register Nodes
    builder.add_node("orchestrator", orchestrator_agent)
    builder.add_node("planning", collector_agent)
    builder.add_node("places", places_agent)
    builder.add_node("itinerary", itinerary_agent)

    # Register Edges
    builder.add_edge(START, "orchestrator")

    # Add your conditional edges here

    return builder


def create_graph(checkpointer):

    builder = build_graph()

    graph = builder.compile(
        checkpointer=checkpointer
    )

    return graph