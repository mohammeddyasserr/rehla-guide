################## for fastapi #########################
import os
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from config.settings import settings
from sqlalchemy.orm import Session
from sqlalchemy import text
from database import get_db

# apis global instances to avoid reloading issues
from services.api_keys_rotator import APIKeyResponse, APIKeysRotator, GroqClientRotator
from services.auth import get_token_verifier, require_app_role
from services.rate_limit import build_rate_limiter_from_env
from rag.embeddings import LocalEmbedder
################## tools testing #####################################
from agent.tools.rag_tool import rag_tool

################### routers #####################################
from routes.chats import router as chats_router
from routes.auth import router as auth_router
from routes.health import router as health_router
from routes.places import router as places_router
from routes.ingestion import router as ingestion_router
from agent.checkpointer import get_checkpointer
from agent.graph.main_graph import create_graph

_DEBUG_ENDPOINTS_ENABLED = os.getenv("ENABLE_DEBUG_ENDPOINTS", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
require_admin = require_app_role("admin")



def _warm_embedder(embedder: LocalEmbedder) -> None:
    """Load the embedding model before the first question arrives.

    Downloading/loading the model on the first RAG request made that answer
    take tens of seconds. Warming it in the background keeps startup fast while
    the first real question finds the model ready.
    """
    try:
        embedder.embed_query("warmup")
    except Exception:  # noqa: BLE001 - warmup must never crash the app
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail fast if Supabase Auth is not configured: the chat API requires it.
    get_token_verifier()
    groq_client_rotator = GroqClientRotator(api_keys_rotator.api_keys)
    app.state.groq_client_rotator = groq_client_rotator
    threading.Thread(
        target=_warm_embedder,
        args=(app.state.global_embedder,),
        name="embedder-warmup",
        daemon=True,
    ).start()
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
# Memory by default; set RATE_LIMIT_BACKEND=redis + REDIS_URL for multi-worker deployments.
app.state.rate_limiter = build_rate_limiter_from_env()


app.include_router(health_router)
app.include_router(chats_router)
app.include_router(auth_router)
app.include_router(places_router)
app.include_router(ingestion_router)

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


# Debug/diagnostic endpoints are off unless explicitly enabled *and* the
# caller is an authenticated admin. They are never registered in production
# by default because they expose key metadata and trigger model/vector work.
if _DEBUG_ENDPOINTS_ENABLED:

    @app.get(
        "/test_api_keys",
        response_model=list[APIKeyResponse],
        dependencies=[Depends(require_admin)],
    )
    def get_api_keys():
        return api_keys_rotator.get_api()

    @app.get("/test_retrieval", dependencies=[Depends(require_admin)])
    def get_retrieval(
        query: str = "mohammed",
        top_k: int = 8,
        dense_top_k: int = 8,
        sparse_top_k: int = 8,
    ):
        return rag_tool(
            query=query,
            embedder=global_embedder,
            top_k=top_k,
            dense_top_k=dense_top_k,
            sparse_top_k=sparse_top_k,
        )