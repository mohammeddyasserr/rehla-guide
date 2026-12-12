import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

load_dotenv(Path(__file__).resolve().parent / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")

# Supabase's pooler closes idle server-side connections. Pre-ping detects a
# dead connection before use, and recycling bounds how long a pooled
# connection can live. Without these, the first request after an idle period
# fails with "server closed the connection unexpectedly".
_engine_options: dict = {"pool_pre_ping": True}
if not str(DATABASE_URL).lower().startswith("sqlite"):
    _engine_options.update(
        pool_recycle=300,
        pool_size=5,
        max_overflow=10,
        pool_timeout=30,
    )

engine = create_engine(DATABASE_URL, **_engine_options)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()