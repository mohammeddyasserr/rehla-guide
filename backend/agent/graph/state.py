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
    # "Show the current plan" and "rerun the places stage with all places"
    # signals from the orchestrator for the revision node.
    show_current_plan: bool
    force_places_rerun: bool
    # The last validated plan text, kept across turns so a repeated "show my
    # plan" request can repeat it without rebuilding anything.
    last_plan_response: str | None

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
    # Destination-level notes (for example cities left out because the trip is
    # too short). Kept apart from per-place warnings so the final plan can
    # surface them without duplicating every price/hours note.
    destination_warnings: list[str]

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
    # Provenance for this turn's knowledge answer (doc_id, score, source).
    rag_citations: list[dict[str, Any]]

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


