from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine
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
    """Wait until the schema is current (Postgres: Alembic, see csdemo.migrate).

    The api container migrates before it starts (``python -m csdemo.migrate``);
    every process only waits here. SQLite (unit tests) uses create_all.
    """
    from csdemo.migrate import wait_for_schema

    wait_for_schema(get_engine())


def get_db() -> Iterator[Session]:
    with get_sessionmaker()() as s:
        yield s
