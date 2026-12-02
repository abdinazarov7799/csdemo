from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings
from . import models_clips  # noqa: F401  (registers the phase-2 tables)
from . import models_montage  # noqa: F401  (registers the phase-5 tables)
from .models import Base


@lru_cache
def get_engine() -> Engine:
    url = get_settings().database_url
    kwargs = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False}}
    return create_engine(url, **kwargs)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def init_db() -> None:
    # MVP: create_all instead of migrations. Introduce Alembic before the first
    # schema change on a database that holds data worth keeping.
    engine = get_engine()
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            # api, worker and bot start together: serialize create_all.
            conn.execute(text("SELECT pg_advisory_xact_lock(724242)"))
        Base.metadata.create_all(conn)


def get_db() -> Iterator[Session]:
    with get_sessionmaker()() as s:
        yield s
