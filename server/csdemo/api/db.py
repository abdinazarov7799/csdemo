from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings
from . import models_clips  # noqa: F401  (registers the phase-2 tables)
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
    Base.metadata.create_all(get_engine())


def get_db() -> Iterator[Session]:
    with get_sessionmaker()() as s:
        yield s
