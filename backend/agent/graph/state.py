# graph/state.py

from typing import Any, TypedDict, Annotated
from langgraph.graph.message import add_messages


class RehlaState(TypedDict, total=False):

    # User & Conversation
    user_id: str
    thread_id: str
    trip_id: str

    # Conversation
    messages: Annotated[list, add_messages]

    # Trip Requirements
    trip_requirements: dict
    missing_information: list[str]
    requires_user_input: bool

    # Places
    selected_places: list[dict]

    

    # Itinerary
    itinerary: dict

    # Route
    starting_point: str | dict[str, Any]
    route: dict

    # Budget
    budget_summary: dict

    # Workflow
    workflow_type: str
    current_task: str
    pending_tasks: list[str]
    completed_tasks: list[str]

    # Agent Results
    agent_results: dict[str, Any]

    # Errors
    errors: list[dict]

    # Final Response
    response: str

    # RAG
    rag_answer: list[dict[str, Any]]
