import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent.i18n import detect_language, localize_warning, normalize_language, t
from database import get_db
from models.chat import ChatMessage, ChatThread
from services.auth import AuthenticatedUser, get_current_user, require_chat_user
from services.rate_limit import rate_limited_chat_user


logger = logging.getLogger(__name__)
# Every chat endpoint requires a verified Supabase user whose application
# role (app_metadata.role) is exactly "user".
router = APIRouter(prefix="/chats", tags=["chats"])

_PREVIEW_LENGTH = 200
# At most three short warnings reach the traveller; the full lists stay in the
# structured plan/budget payloads for debugging and the frontend details view.
_USER_WARNING_LIMIT = 3

# Markdown that would otherwise leak into sidebar titles and previews.
_PREVIEW_MARKDOWN = re.compile(r"(\*\*|__|`|^#{1,6}\s+|^[*\-+]\s+)", re.MULTILINE)


def _plain_preview(text: str) -> str:
    cleaned = _PREVIEW_MARKDOWN.sub("", text or "")
    return " ".join(cleaned.split())[:_PREVIEW_LENGTH]


def _localize_plan_payloads(trip_plan, budget_summary, lang):
    """Arabic warning text for the stored and returned plan payloads.

    Internal warnings are English diagnostics. They are localized for display
    only; the graph state keeps the original values. Place names inside a
    warning are replaced with the stored Arabic name when one is available.
    """
    if normalize_language(lang) != "ar":
        return trip_plan, budget_summary

    name_map: dict[str, str] = {}
    for place in (budget_summary or {}).get("included_places") or []:
        english = place.get("place_name")
        arabic = place.get("place_name_ar")
        if english and arabic:
            name_map[str(english)] = str(arabic)

    def localize_list(values):
        return [
            localize_warning(lang, value, name_map=name_map)
            for value in values or []
        ]

    if trip_plan:
        trip_plan = {
            **trip_plan,
            "warnings": localize_list(trip_plan.get("warnings")),
            "days": [
                {
                    **day,
                    "warnings": localize_list(day.get("warnings")),
                    "stops": [
                        {**stop, "warnings": localize_list(stop.get("warnings"))}
                        for stop in day.get("stops") or []
                    ],
                }
                for day in trip_plan.get("days") or []
            ],
        }
    if budget_summary:
        budget_summary = {
            **budget_summary,
            "budget_warnings": localize_list(budget_summary.get("budget_warnings")),
            "included_places": [
                {**place, "warnings": localize_list(place.get("warnings"))}
                for place in budget_summary.get("included_places") or []
            ],
            "excluded_places": [
                {**place, "warnings": localize_list(place.get("warnings"))}
                for place in budget_summary.get("excluded_places") or []
            ],
        }
    return trip_plan, budget_summary


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    chat_id: UUID | None = None


class ChatResponse(BaseModel):
    chat_id: UUID
    message: str
    requires_user_input: bool
    trip_plan: dict | None = None
    budget_summary: dict | None = None
    warnings: list[str] = Field(default_factory=list)
    citations: list[dict] = Field(default_factory=list)
    apis_used: list[str] = Field(default_factory=list)
    # "en" or "ar": lets the client render the reply right-to-left for Arabic.
    response_language: str = "en"


class ChatMessageResponse(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    trip_plan: dict | None = None
    budget_summary: dict | None = None
    warnings: list[str] = Field(default_factory=list)
    citations: list[dict] = Field(default_factory=list)
    response_language: str | None = None

    model_config = {"from_attributes": True}

    @field_validator("warnings", "citations", mode="before")
    @classmethod
    def _none_to_list(cls, value):
        # Messages written before the structured columns existed have NULL.
        return value or []


class ChatSummaryResponse(BaseModel):
    chat_id: UUID
    created_at: datetime
    updated_at: datetime
    # Stable title from the first user turn, plus the latest message preview.
    title: str | None = None
    last_message_role: Literal["user", "assistant"] | None = None
    last_message_preview: str | None = None


def _owned_thread(db: Session, chat_id: UUID, user: AuthenticatedUser) -> ChatThread:
    """The caller's thread, or 404 (also for other users' and legacy threads)."""
    thread = db.get(ChatThread, chat_id)
    if thread is None or thread.owner_id != user.user_id:
        raise HTTPException(status_code=404, detail="Chat was not found.")
    return thread


def _next_message_timestamp(db: Session, thread_id: UUID) -> datetime:
    latest = (
        db.query(func.max(ChatMessage.created_at))
        .filter(ChatMessage.thread_id == thread_id)
        .scalar()
    )
    timestamp = datetime.now(timezone.utc)
    if latest is not None:
        if latest.tzinfo is None:
            latest = latest.replace(tzinfo=timezone.utc)
        timestamp = max(timestamp, latest + timedelta(microseconds=1))
    return timestamp


_RETRY_WINDOW = timedelta(minutes=15)
_RECENT_THREAD_SCAN_LIMIT = 20


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _is_recent(value: datetime | None) -> bool:
    value = _as_utc(value)
    return value is not None and value >= datetime.now(timezone.utc) - _RETRY_WINDOW


def _tail_messages(db: Session, thread_id: UUID, limit: int = 2) -> list[ChatMessage]:
    """The newest messages for a thread, restored to chronological order."""
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.thread_id == thread_id)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()
    return rows


def _recent_orphan_thread(
    db: Session, user: AuthenticatedUser, message: str
) -> ChatThread | None:
    """A recent single-user-message thread left by a failed new-chat attempt.

    The client never learned the chat id because the request failed, so a
    retry without `chat_id` would otherwise create a second thread and store
    the same user turn twice. Reusing the orphan is an idempotent retry
    without a schema change.
    """
    cutoff = datetime.now(timezone.utc) - _RETRY_WINDOW
    threads = (
        db.query(ChatThread)
        .filter(ChatThread.owner_id == user.user_id)
        .order_by(ChatThread.updated_at.desc(), ChatThread.thread_id.desc())
        .limit(_RECENT_THREAD_SCAN_LIMIT)
        .all()
    )
    for thread in threads:
        updated = _as_utc(thread.updated_at)
        if updated is None or updated < cutoff:
            continue
        messages = _tail_messages(db, thread.thread_id, limit=2)
        if (
            len(messages) == 1
            and messages[0].role == "user"
            and messages[0].content == message
        ):
            return thread
    return None


def _completed_turn_response(
    thread_id: UUID,
    user_content: str,
    assistant_message: ChatMessage,
) -> ChatResponse:
    """Return a stored answer for a retry of an already-finished turn."""
    content = assistant_message.content
    language = normalize_language(
        assistant_message.response_language
        or detect_language(content)
        or detect_language(user_content)
    )
    return ChatResponse(
        chat_id=thread_id,
        message=content,
        requires_user_input=content.rstrip().endswith(("?", "؟")),
        trip_plan=assistant_message.trip_plan,
        budget_summary=assistant_message.budget_summary,
        warnings=list(assistant_message.warnings or []),
        citations=list(assistant_message.citations or []),
        response_language=language,
    )


@router.post("", response_model=ChatResponse)
def send_message(
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(rate_limited_chat_user),
) -> ChatResponse:
    reuse_user_message = False
    if payload.chat_id:
        # Ownership is verified before the graph runs: its checkpoint is keyed
        # by the chat id, so another user's id must never reach it.
        thread = _owned_thread(db, payload.chat_id, user)
        thread_id = thread.thread_id
        tail = _tail_messages(db, thread_id, limit=2)
        if (
            tail
            and tail[-1].role == "user"
            and tail[-1].content == payload.message
            and _is_recent(tail[-1].created_at)
        ):
            # A previous attempt stored this user turn but never finished it.
            # Reuse it instead of writing the same turn again.
            reuse_user_message = True
        elif (
            len(tail) == 2
            and tail[0].role == "user"
            and tail[0].content == payload.message
            and tail[1].role == "assistant"
            and _is_recent(tail[1].created_at)
        ):
            # The previous attempt finished but the client did not receive the
            # response. Return the stored answer without a second graph run.
            return _completed_turn_response(thread_id, payload.message, tail[1])
    else:
        thread = _recent_orphan_thread(db, user, payload.message)
        if thread is not None:
            thread_id = thread.thread_id
            reuse_user_message = True
        else:
            thread_id = uuid4()
            thread = ChatThread(thread_id=thread_id, owner_id=user.user_id)
            db.add(thread)
            db.flush()

    thread.updated_at = datetime.now(timezone.utc)
    if not reuse_user_message:
        db.add(
            ChatMessage(
                thread_id=thread_id,
                role="user",
                content=payload.message,
                created_at=_next_message_timestamp(db, thread_id),
            )
        )
    db.commit()

    groq_client_rotator = request.app.state.groq_client_rotator
    try:
        with groq_client_rotator.track_usage() as apis_used:
            result = request.app.state.chat_graph.invoke(
                {"messages": [{"role": "user", "content": payload.message}]},
                config={"configurable": {"thread_id": str(thread_id)}},
            )
    except Exception:
        logger.exception("Chat graph invocation failed for thread %s", thread_id)
        raise HTTPException(
            status_code=502,
            detail=t(detect_language(payload.message), "assistant_unavailable"),
            # Let API clients retry the same thread instead of starting over.
            headers={"X-Chat-Id": str(thread_id)},
        )

    response_language = normalize_language(result.get("response_language"))
    assistant_message = result.get("response") or t(response_language, "plan_ready")

    trip_plan = result.get("trip_plan") or None
    budget_summary = result.get("budget_summary") or None
    trip_plan, budget_summary = _localize_plan_payloads(
        trip_plan, budget_summary, response_language
    )
    warnings: list[str] = []
    for source in (
        (trip_plan or {}).get("warnings"),
        (budget_summary or {}).get("budget_warnings"),
    ):
        for warning in source or []:
            if warning not in warnings:
                warnings.append(warning)
    # The traveller sees at most three short notes. Remaining diagnostics stay
    # in the structured payloads (warnings_all / budget_warnings) and logs.
    if len(warnings) > _USER_WARNING_LIMIT:
        logger.debug(
            "Chat %s shows %s of %s warnings; the rest stay in structured data.",
            thread_id,
            _USER_WARNING_LIMIT,
            len(warnings),
        )
        warnings = warnings[:_USER_WARNING_LIMIT]
    citations = list(result.get("rag_citations") or [])

    db.add(
        ChatMessage(
            thread_id=thread_id,
            role="assistant",
            content=assistant_message,
            trip_plan=trip_plan,
            budget_summary=budget_summary,
            warnings=warnings,
            citations=citations,
            response_language=response_language,
            created_at=_next_message_timestamp(db, thread_id),
        )
    )
    db.commit()

    return ChatResponse(
        chat_id=thread_id,
        message=assistant_message,
        requires_user_input=bool(result.get("requires_user_input")),
        trip_plan=trip_plan,
        budget_summary=budget_summary,
        warnings=warnings,
        citations=citations,
        apis_used=list(dict.fromkeys(apis_used)),
        response_language=response_language,
    )


@router.get("", response_model=list[ChatSummaryResponse])
def list_chats(
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(get_current_user),
    user_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ChatSummaryResponse]:
    """List chats for the caller, or for a specified user when called by an admin."""
    if user.app_role == "admin" and user_id is None:
        raise HTTPException(status_code=403, detail="Admins must specify a user_id when listing chats.")
    if user.app_role not in ("user", "admin"):
        raise HTTPException(status_code=403, detail="This account is not allowed to use the chat.")

    target_user_id = user_id or user.user_id
    if target_user_id != user.user_id and user.app_role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can list another user's chats.")

    threads = (
        db.query(ChatThread)
        .filter(ChatThread.owner_id == target_user_id)
        .order_by(ChatThread.updated_at.desc(), ChatThread.thread_id.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )
    if not threads:
        return []

    ranked = (
        select(
            ChatMessage.thread_id,
            ChatMessage.role,
            ChatMessage.content,
            func.row_number()
            .over(
                partition_by=ChatMessage.thread_id,
                order_by=(ChatMessage.created_at.desc(), ChatMessage.id.desc()),
            )
            .label("rank"),
        )
        .where(ChatMessage.thread_id.in_([thread.thread_id for thread in threads]))
        .subquery()
    )
    latest = {
        row.thread_id: row
        for row in db.execute(
            select(ranked.c.thread_id, ranked.c.role, ranked.c.content).where(ranked.c.rank == 1)
        )
    }

    # A stable title comes from the first user message, not from the latest
    # assistant message (which made many rows look identical after a failure).
    first_ranked = (
        select(
            ChatMessage.thread_id,
            ChatMessage.content,
            func.row_number()
            .over(
                partition_by=ChatMessage.thread_id,
                order_by=(ChatMessage.created_at.asc(), ChatMessage.id.asc()),
            )
            .label("rank"),
        )
        .where(
            ChatMessage.thread_id.in_([thread.thread_id for thread in threads]),
            ChatMessage.role == "user",
        )
        .subquery()
    )
    firsts = {
        row.thread_id: row.content
        for row in db.execute(
            select(first_ranked.c.thread_id, first_ranked.c.content).where(first_ranked.c.rank == 1)
        )
    }

    summaries = []
    for thread in threads:
        last = latest.get(thread.thread_id)
        first = firsts.get(thread.thread_id)
        summaries.append(
            ChatSummaryResponse(
                chat_id=thread.thread_id,
                created_at=thread.created_at,
                updated_at=thread.updated_at,
                title=_plain_preview(first) if first else None,
                last_message_role=last.role if last else None,
                last_message_preview=_plain_preview(last.content) if last else None,
            )
        )
    return summaries


@router.get("/{chat_id}/messages", response_model=list[ChatMessageResponse])
def get_chat_messages(
    chat_id: UUID,
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_chat_user),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[ChatMessageResponse]:
    _owned_thread(db, chat_id, user)

    messages = (
        db.query(ChatMessage)
        .filter(ChatMessage.thread_id == chat_id)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
        .all()
    )
    messages.reverse()
    return [ChatMessageResponse.model_validate(message) for message in messages]
