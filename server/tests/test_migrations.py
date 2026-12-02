"""Alembic migrations: fresh upgrade, legacy (create_all) stamping, wait_for_schema.

Postgres cases run when CSDEMO_TEST_PG_URL points at a database the test user
may create schemas in, e.g.
postgresql+psycopg://csdemo:csdemo@localhost:5432/csdemo_ops
Each test works in its own throwaway schema (search_path), so no CREATE DATABASE
right is needed.
"""

from __future__ import annotations

import os
import threading
import time
import uuid

import pytest
from sqlalchemy import create_engine, inspect, text

from csdemo import migrate as m

PG_URL = os.environ.get("CSDEMO_TEST_PG_URL", "")


def _tables(url: str) -> set[str]:
    e = create_engine(url)
    try:
        with e.connect() as c:
            return set(inspect(c).get_table_names())
    finally:
        e.dispose()


def _rev(url: str) -> str | None:
    e = create_engine(url)
    try:
        with e.connect() as c:
            return m.current_revision(c)
    finally:
        e.dispose()


def _drift(url: str) -> list:
    e = create_engine(url)
    try:
        with e.connect() as c:
            return m.schema_diff(c)
    finally:
        e.dispose()


def test_single_head_and_baseline():
    assert m.head_revision()
    assert m.BASELINE_REVISION == "0001"


def test_sqlite_fresh_upgrade_matches_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    assert m.migrate(url) == "created"
    assert _rev(url) == m.head_revision()
    assert "matches" in _tables(url) and "alembic_version" in _tables(url)
    assert _drift(url) == []
    # Idempotent.
    assert m.migrate(url) == "upgraded"


def test_sqlite_legacy_create_all_is_stamped(tmp_path):
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    e = create_engine(url)
    m.create_all_sqlite(e)
    with e.begin() as c:
        c.execute(text("INSERT INTO matches (status, map, tickrate, rounds_total, duration_s, team1_name, "
                       "team2_name, team1_score, team2_score, score_t, score_ct, uploaded_at) VALUES "
                       "('parsed','de_mirage',64,24,1.0,'a','b',13,11,11,13,'2026-01-01')"))
    e.dispose()
    assert m.migrate(url) == "stamped"
    assert _rev(url) == m.head_revision()
    e = create_engine(url)
    with e.connect() as c:
        assert c.execute(text("SELECT count(*) FROM matches")).scalar() == 1
    e.dispose()


def test_wait_for_schema_sqlite_creates_tables(tmp_path):
    e = create_engine(f"sqlite:///{tmp_path / 'w.db'}")
    m.wait_for_schema(e)
    assert "clips" in inspect(e).get_table_names()
    e.dispose()


# ----------------------------------------------------------------------------- Postgres


@pytest.fixture
def pg_schemas():
    """Factory of throwaway Postgres schemas; returns a URL bound to each."""
    if not PG_URL:
        pytest.skip("CSDEMO_TEST_PG_URL not set")
    admin = create_engine(PG_URL)
    names: list[str] = []

    def make() -> str:
        name = f"mig_{uuid.uuid4().hex[:10]}"
        with admin.begin() as c:
            c.execute(text(f'CREATE SCHEMA "{name}"'))
        names.append(name)
        sep = "&" if "?" in PG_URL else "?"
        return f"{PG_URL}{sep}options=-csearch_path%3D{name}"

    yield make
    with admin.begin() as c:
        for name in names:
            c.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
    admin.dispose()


@pytest.fixture
def pg_schema(pg_schemas):
    return pg_schemas()


def _pg_schema_snapshot(url: str) -> dict:
    """Columns, indexes, constraints of every app table (alembic_version excluded)."""
    e = create_engine(url)
    try:
        with e.connect() as c:
            insp = inspect(c)
            out = {}
            for t in sorted(set(insp.get_table_names()) - {"alembic_version"}):
                out[t] = {
                    "cols": [(col["name"], str(col["type"]), col["nullable"], str(col.get("default")))
                             for col in insp.get_columns(t)],
                    "idx": sorted((i["name"], tuple(i["column_names"]), i["unique"]) for i in insp.get_indexes(t)),
                    "uq": sorted((u["name"], tuple(u["column_names"])) for u in insp.get_unique_constraints(t)),
                    "fk": sorted((f["name"], tuple(f["constrained_columns"]), f["referred_table"],
                                  str(f.get("options"))) for f in insp.get_foreign_keys(t)),
                    "pk": insp.get_pk_constraint(t)["constrained_columns"],
                }
            return out
    finally:
        e.dispose()


def test_pg_fresh_upgrade_equals_create_all(pg_schemas):
    migrated_url, created_url = pg_schemas(), pg_schemas()
    assert m.migrate(migrated_url) == "created"
    assert _rev(migrated_url) == m.head_revision()
    assert _drift(migrated_url) == []
    # Same schema as the old create_all path produced, constraint names included.
    e = create_engine(created_url)
    with e.begin() as c:
        m.import_all_models().create_all(c)
    e.dispose()
    migrated, created = _pg_schema_snapshot(migrated_url), _pg_schema_snapshot(created_url)
    assert created.keys() == migrated.keys()
    assert len(created) == 20  # 19 baseline tables + session_versions (0002)
    for t in migrated:
        assert created[t] == migrated[t], t


def test_pg_legacy_create_all_stamped_then_upgraded(pg_schema):
    e = create_engine(pg_schema)
    with e.begin() as c:
        m.import_all_models().create_all(c)
        c.execute(text("INSERT INTO matches (status, map, tickrate, rounds_total, duration_s, team1_name, "
                       "team2_name, team1_score, team2_score, score_t, score_ct, uploaded_at) VALUES "
                       "('parsed','de_mirage',64,24,1.0,'a','b',13,11,11,13,now())"))
    e.dispose()
    assert "alembic_version" not in _tables(pg_schema)
    assert m.migrate(pg_schema) == "stamped"
    assert _rev(pg_schema) == m.head_revision()
    assert _drift(pg_schema) == []
    e = create_engine(pg_schema)
    with e.connect() as c:
        assert c.execute(text("SELECT count(*) FROM matches")).scalar() == 1
    e.dispose()
    # A second start is a no-op upgrade.
    assert m.migrate(pg_schema) == "upgraded"


def test_pg_wait_for_schema_blocks_until_migrated(pg_schema):
    e = create_engine(pg_schema)
    with pytest.raises(RuntimeError, match="python -m csdemo.migrate"):
        m.wait_for_schema(e, timeout_s=0.5, poll_s=0.1)
    t = threading.Thread(target=lambda: (time.sleep(0.5), m.migrate(pg_schema)))
    t.start()
    m.wait_for_schema(e, timeout_s=60, poll_s=0.2)
    t.join()
    assert "clips" in inspect(e).get_table_names()
    e.dispose()


def test_pg_concurrent_migrators(pg_schema):
    results: list[str] = []
    ts = [threading.Thread(target=lambda: results.append(m.migrate(pg_schema))) for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(results) == ["created", "upgraded", "upgraded"]
    assert _rev(pg_schema) == m.head_revision()
