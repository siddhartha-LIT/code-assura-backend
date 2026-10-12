"""Central database engine and session configuration."""

from contextvars import ContextVar
from threading import get_ident

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from app.core.config import settings

DATABASE_URL = settings.database_url
REQUEST_SESSION_SCOPE: ContextVar[object | None] = ContextVar(
    "request_session_scope", default=None
)


def _session_scope() -> object:
    request_scope = REQUEST_SESSION_SCOPE.get()
    return request_scope if request_scope is not None else get_ident()

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False}
    if DATABASE_URL.startswith("sqlite")
    else {},
)

# The oltp schema is created by migrations (migrations/env.py), never on import.
SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
SessionLocal = scoped_session(
    SessionFactory,
    scopefunc=_session_scope,
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        SessionLocal.remove()
