from fastapi import APIRouter

from backend.agents.travel_agent import travel_agent
from backend.models.chat import ChatRequest, ChatResponse

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
def chat(payload: ChatRequest) -> ChatResponse:
    return ChatResponse(answer=travel_agent.answer(payload.message))
