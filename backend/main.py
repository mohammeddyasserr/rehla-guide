################## for fastapi #########################
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from config.settings import settings
from sqlalchemy.orm import Session
from sqlalchemy import text
from database import get_db

# apis global instances to avoid reloading issues
from services.api_keys_rotator import APIKeyResponse, APIKeysRotator, GroqClientRotator
from services.auth import get_token_verifier
from rag.embeddings import LocalEmbedder
################## tools testing #####################################
from agent.tools.rag_tool import rag_tool

################### routers #####################################
from routes.chats import router as chats_router
from routes.auth import router as auth_router
from routes.places import router as places_router
from agent.checkpointer import get_checkpointer
from agent.graph.main_graph import create_graph



@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail fast if Supabase Auth is not configured: the chat API requires it.
    get_token_verifier()
    groq_client_rotator = GroqClientRotator(api_keys_rotator.api_keys)
    app.state.groq_client_rotator = groq_client_rotator
    with get_checkpointer() as checkpointer:
        app.state.chat_graph = create_graph(
            checkpointer,
            groq_client_rotator,
            app.state.global_embedder,
        )
        yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)

api_keys_rotator = APIKeysRotator()
global_embedder = LocalEmbedder()
app.state.global_embedder = global_embedder
app.state.api_keys_rotator = api_keys_rotator


app.include_router(chats_router)
app.include_router(auth_router)
app.include_router(places_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def health(db: Session = Depends(get_db)):
    result = db.execute(text("SELECT 1"))
    return {"database": result.scalar()}


@app.get("/test_api_keys", response_model=list[APIKeyResponse])
def get_api_keys():
    return api_keys_rotator.get_api()


@app.get("/test_retrieval")
def get_retrieval(query: str = "mohammed", top_k: int = 8, dense_top_k: int = 8, sparse_top_k: int = 8):
    return rag_tool(
        query=query,
        embedder=global_embedder,
        top_k=top_k,
        dense_top_k=dense_top_k,
        sparse_top_k=sparse_top_k,
    )