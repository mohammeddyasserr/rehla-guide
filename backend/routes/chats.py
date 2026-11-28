import logging
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent.i18n import detect_language, normalize_language, t
from database import get_db
from models.chat import ChatMessage, ChatThread
from services.auth import AuthenticatedUser, get_current_user, require_chat_user


logger = logging.getLogger(__name__)
# Every chat endpoint requires a verified Supabase user whose application
# role (app_metadata.role) is exactly "user".
router = APIRouter(prefix="/chats", tags=["chats"])

_PREVIEW_LENGTH = 200


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    chat_id: UUID | None = None


class ChatResponse(BaseModel):
    chat_id: UUID
    message: str
    requires_user_input: bool
    trip_plan: dict | None = None
    apis_used: list[str] = Field(default_factory=list)
    # "en" or "ar": lets the client render the reply right-to-left for Arabic.
    response_language: str = "en"


class ChatMessageResponse(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ChatSummaryResponse(BaseModel):
    chat_id: UUID
    created_at: datetime
    updated_at: datetime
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


@router.post("", response_model=ChatResponse)
def send_message(
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_chat_user),
) -> ChatResponse:
    if payload.chat_id:
        # Ownership is verified before the graph runs: its checkpoint is keyed
        # by the chat id, so another user's id must never reach it.
        thread = _owned_thread(db, payload.chat_id, user)
        thread_id = thread.thread_id
    else:
        thread_id = uuid4()
        thread = ChatThread(thread_id=thread_id, owner_id=user.user_id)
        db.add(thread)
        db.flush()

    thread.updated_at = datetime.now(timezone.utc)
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
        logger.error("Chat graph invocation failed for thread %s", thread_id)
        raise HTTPException(
            status_code=502,
            detail=t(detect_language(payload.message), "assistant_unavailable"),
        )

    response_language = normalize_language(result.get("response_language"))
    assistant_message = result.get("response") or t(response_language, "plan_ready")
    db.add(
        ChatMessage(
            thread_id=thread_id,
            role="assistant",
            content=assistant_message,
            created_at=_next_message_timestamp(db, thread_id),
        )
    )
    db.commit()

    return ChatResponse(
        chat_id=thread_id,
        message=assistant_message,
        requires_user_input=bool(result.get("requires_user_input")),
        trip_plan=result.get("trip_plan"),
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

    summaries = []
    for thread in threads:
        last = latest.get(thread.thread_id)
        summaries.append(
            ChatSummaryResponse(
                chat_id=thread.thread_id,
                created_at=thread.created_at,
                updated_at=thread.updated_at,
                last_message_role=last.role if last else None,
                last_message_preview=last.content[:_PREVIEW_LENGTH] if last else None,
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
