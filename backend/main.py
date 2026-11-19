from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from config.settings import settings
from sqlalchemy.orm import Session
from sqlalchemy import text

from database import get_db

app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def health(db: Session = Depends(get_db)) :
    result = db.execute(text("SELECT 1"))
    return {"database": result.scalar()}
