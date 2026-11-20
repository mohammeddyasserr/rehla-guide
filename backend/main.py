################## for fastapi #########################
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from config.settings import settings
from sqlalchemy.orm import Session
from sqlalchemy import text
from database import get_db

# apis global instances to avoid reloading issues
from services.api_keys_rotator import APIKeyResponse, APIKeysRotator
from rag.embeddings import LocalEmbedder
################## tools testing #####################################
from agents.tools.rag_tool import rag_tool

################### routers #####################################
from routes.upload import router as upload_router



app = FastAPI(title=settings.app_name)

api_keys_rotator = APIKeysRotator()
global_embedder = LocalEmbedder()
app.state.global_embedder = global_embedder
app.state.api_keys_rotator = api_keys_rotator


app.include_router(upload_router)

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
    result = rag_tool(
        query=query,
        embedder=global_embedder,
        top_k=top_k,
        dense_top_k=dense_top_k,
        sparse_top_k=sparse_top_k,
    )
    return result.model_dump()