"""Database schema management (Alembic).

``python -m csdemo.migrate`` brings the database to the newest migration. The
api container runs it before uvicorn starts (docker-entrypoint.sh, only when
``CSDEMO_MIGRATE_ON_START=true``); the worker and the bot only wait until the
schema is current (:func:`wait_for_schema`).

Databases created by the pre-Alembic code (``Base.metadata.create_all``) have
the tables but no ``alembic_version`` table: they are stamped at the baseline
revision (which is exactly that schema) and then upgraded normally.

SQLite (unit tests, throwaway dev setups) keeps using ``create_all``.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from sqlalchemy import MetaData, create_engine, inspect, pool, text
from sqlalchemy.engine import Connection, Engine

log = logging.getLogger("csdemo.migrate")

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
# Revision that equals the schema the old create_all code produced.
BASELINE_REVISION = "0001"
# A table every create_all-era database has: its presence without
# alembic_version marks a legacy install that must be stamped, not created.
CORE_TABLE = "matches"
# Serializes concurrent migrators (two api replicas, a manual run, ...).
ADVISORY_LOCK_ID = 724242


def import_all_models() -> MetaData:
    """Import every module that declares tables and return the shared metadata."""
    from csdemo.api import models, models_analytics, models_clips, models_montage  # noqa: F401
    from csdemo.importer import models as import_models  # noqa: F401

    return models.Base.metadata


def alembic_config(connection: Connection | None = None, url: str | None = None):
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    if url:
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def head_revision() -> str:
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(alembic_config()).get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"expected exactly one migration head, found {heads}")
    return heads[0]


def current_revision(conn: Connection) -> str | None:
    from alembic.runtime.migration import MigrationContext

    return MigrationContext.configure(conn).get_current_revision()


def _database_url(url: str | None) -> str:
    if url:
        return url
    from csdemo.api.config import get_settings

    return get_settings().database_url


def schema_diff(conn: Connection) -> list:
    """Differences between the live schema and the models (empty = in sync)."""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    return compare_metadata(ctx, import_all_models())


def migrate(url: str | None = None) -> str:
    """Upgrade the database to head (stamping legacy create_all databases first).

    Returns what happened: ``"created"``, ``"stamped"`` or ``"upgraded"``.
    """
    from alembic import command

    engine = create_engine(_database_url(url), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            pg = conn.dialect.name == "postgresql"
            if pg:
                # Session-level lock, committed at once so that alembic starts
                # its own transaction on a clean connection.
                conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": ADVISORY_LOCK_ID})
                conn.commit()
            try:
                tables = set(inspect(conn).get_table_names())
                cfg = alembic_config(connection=conn)
                outcome = "upgraded"
                if current_revision(conn) is None:
                    if CORE_TABLE in tables:
                        log.warning(
                            "database was created without migrations (create_all); "
                            "stamping it at the baseline revision %s",
                            BASELINE_REVISION,
                        )
                        command.stamp(cfg, BASELINE_REVISION)
                        conn.commit()
                        outcome = "stamped"
                    else:
                        outcome = "created"
                before = current_revision(conn)
                command.upgrade(cfg, "head")
                conn.commit()
                after = current_revision(conn)
                log.info("database schema: %s -> %s (%s)", before or "empty", after, outcome)
                diff = schema_diff(conn)
                if diff:
                    # Not fatal: a legacy database may miss something the
                    # baseline assumes; the operator has to look at it.
                    log.warning("database schema differs from the models after migrating: %s", diff)
                return outcome
            finally:
                if pg:
                    conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": ADVISORY_LOCK_ID})
                    conn.commit()
    finally:
        engine.dispose()


def create_all_sqlite(engine: Engine) -> None:
    import_all_models().create_all(engine)


def wait_for_schema(engine: Engine, timeout_s: float = 600.0, poll_s: float = 2.0) -> None:
    """Block until the database schema is at the newest migration.

    Used by every process except the migrator (api lifespan, worker, bot, CLI
    tools). SQLite databases are created directly from the models instead.
    """
    if engine.dialect.name == "sqlite":
        create_all_sqlite(engine)
        return
    head = head_revision()
    deadline = time.monotonic() + timeout_s
    warned = False
    while True:
        try:
            with engine.connect() as conn:
                cur = current_revision(conn)
        except Exception as e:  # database still starting
            cur = f"unavailable ({e.__class__.__name__})"
        if cur == head:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"database schema is at {cur!r}, expected {head!r}; run `python -m csdemo.migrate` "
                "(the api container does this at start when CSDEMO_MIGRATE_ON_START=true)"
            )
        if not warned:
            log.info("waiting for database migrations (current %r, head %r)", cur, head)
            warned = True
        time.sleep(poll_s)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m csdemo.migrate", description=__doc__.split("\n\n")[0])
    p.add_argument("--url", help="database URL (default: CSDEMO_DATABASE_URL)")
    p.add_argument("--check", action="store_true", help="only report current/head revision and drift; exit 1 if behind")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("alembic.runtime.plugins", "alembic.ddl.postgresql"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if args.check:
        engine = create_engine(_database_url(args.url), poolclass=pool.NullPool)
        with engine.connect() as conn:
            cur, head = current_revision(conn), head_revision()
            diff = schema_diff(conn) if cur else []
        engine.dispose()
        print(f"current={cur} head={head} drift={len(diff)}")
        for d in diff:
            print(f"  {d}")
        return 0 if cur == head and not diff else 1
    migrate(args.url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
