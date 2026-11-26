# graph/state.py

from operator import add, or_
from typing import Any, TypedDict, Annotated
from langgraph.graph.message import add_messages



class Feedback(TypedDict):
    destination: str
    error: str

class RehlaState(TypedDict, total=False):

    # User & Conversation
    user_id: str
    thread_id: str
    trip_id: str
    requires_user_input: bool
    response: str | None
    # "en" or "ar"; chosen per turn by the orchestrator and kept across turns.
    response_language: str

    # Conversation
    messages: Annotated[list, add_messages]

    # Trip Requirements
    trip_requirements: dict
    missing_information: list[str]

    # Per-turn interpretation and outputs (reset by the orchestrator each turn)
    trip_updates: dict
    knowledge_question: str | None
    knowledge_answer: str | None
    clarification_prompt: str | None
    itinerary_edits: dict

    # The planning question the assistant is waiting on, kept across turns so
    # short answers ("Egyptian Civilization", "2", "yes") are read as answers:
    # {"kind": "choice", "target": "must_visit_places" | "remove_places",
    #  "requests": [{"requested_name", "options": [names]}], "question"}
    # {"kind": "details" | "confirm", "question", "fields"?}
    pending_clarification: dict | None

    # Active plan revision: earliest stage to rerun, a snapshot of the
    # previous valid plan for rollback, and the change descriptions.
    revision: dict | None

    # Places
    selected_places: list[dict]

    #trip plan
    trip_plan: dict[str, Any]
    plan_valid: bool
    validation_errors: list[str]
    validation_retries: int
    retry_scheduler: bool
    retry_budget: bool
    errors: list[dict[str, Any]]

    # Route
    # starting_point: str | dict[str, Any]
    # route: dict

    # Budget
    budget_summary: dict
    budget_retries: int
    pending_budget_decision: dict | None

    # RAG
    rag_answer: Annotated[list[dict[str, Any]], add]

    # # Workflow
    workflow_type: str
    # current_task: str
    # pending_tasks: list[str]
    # completed_tasks: list[str]

    # Agent Results
    agent_results: Annotated[dict[str, Any], or_]

    #  feedback: Annotated[list[Feedback], add]
    
    # # Errors
    # errors: list[dict]


