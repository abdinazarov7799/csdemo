"""Alembic environment for csdemo.

The URL is taken from ``config.attributes["connection"]`` (an open connection,
used by ``csdemo.migrate``), else ``sqlalchemy.url`` from the config, else
``CSDEMO_DATABASE_URL`` via the app settings.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from csdemo.migrate import import_all_models

config = context.config
target_metadata = import_all_models()


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url
    from csdemo.api.config import get_settings

    return get_settings().database_url


def _configure(**kw) -> None:
    context.configure(
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        render_as_batch=kw.pop("render_as_batch", False),
        **kw,
    )


def run_migrations_offline() -> None:
    _configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    conn = config.attributes.get("connection")
    if conn is not None:
        _configure(connection=conn, render_as_batch=conn.dialect.name == "sqlite")
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        _configure(connection=connection, render_as_batch=connection.dialect.name == "sqlite")
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
