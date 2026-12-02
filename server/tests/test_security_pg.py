"""Row-lock regression tests that need real PostgreSQL (SQLite ignores SELECT ... FOR UPDATE).

Run with CSDEMO_TEST_PG_URL=postgresql+psycopg://user:pw@host/db (a database the
user may create schemas in); every test uses its own throwaway schema.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text

from tests.test_clips import _clear_caches

PG_URL = os.environ.get("CSDEMO_TEST_PG_URL", "")
pytestmark = pytest.mark.skipif(not PG_URL, reason="CSDEMO_TEST_PG_URL not set")


@pytest.fixture
def pg(tmp_path, monkeypatch):
    schema = f"secfix_{uuid.uuid4().hex[:10]}"
    admin = create_engine(PG_URL)
    with admin.begin() as c:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
    sep = "&" if "?" in PG_URL else "?"
    monkeypatch.setenv("CSDEMO_DATABASE_URL", f"{PG_URL}{sep}options=-csearch_path%3D{schema}")
    monkeypatch.setenv("CSDEMO_DATA_DIR", str(tmp_path / "data"))
    _clear_caches()
    from csdemo import migrate
    from csdemo.api.config import get_settings
    from csdemo.api.db import get_engine

    migrate.migrate(get_settings().database_url)  # Alembic, like the api container
    yield tmp_path
    get_engine().dispose()
    _clear_caches()
    with admin.begin() as c:
        c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin.dispose()


def _expired_archive(tmp_path) -> tuple[int, str]:
    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models import Match
    from csdemo.api.models_clips import DemoArchive

    f = tmp_path / "match.dem.zst"
    f.write_bytes(b"x")
    with get_sessionmaker()() as s:
        m = Match(status="parsed", original_filename="m.dem")
        s.add(m)
        s.flush()
        s.add(DemoArchive(match_id=m.id, path=str(f), size=1, expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
        s.commit()
        return m.id, str(f)


def test_clip_request_and_archive_cleanup_cannot_interleave(pg):
    """The request locks the archive row, checks it and inserts its clip; a concurrent
    cleanup waits for that and then sees the queued clip, so the demo stays."""
    from pathlib import Path

    from csdemo.api.db import get_sessionmaker
    from csdemo.api.models_clips import Clip
    from csdemo.archive import cleanup_expired_archives, lock_archive

    mid, path = _expired_archive(pg)
    result = {}
    with get_sessionmaker()() as s:
        assert lock_archive(s, mid) is not None
        th = threading.Thread(target=lambda: result.setdefault("n", cleanup_expired_archives()))
        th.start()
        time.sleep(1.0)
        assert th.is_alive(), "cleanup did not wait for the clip request's row lock"
        s.add(Clip(match_id=mid, round=1, kind="ace", steamid="1", player_name="p", start_tick=1, end_tick=2,
                   status="queued", created_at=datetime.now(timezone.utc) - timedelta(days=1)))  # fmt: skip
        s.commit()
    th.join(10)
    assert result["n"] == 0 and Path(path).exists()


def test_cleanup_first_then_request_sees_no_archive(pg):
    from csdemo.api.db import get_sessionmaker
    from csdemo.archive import cleanup_expired_archives, lock_archive

    mid, _ = _expired_archive(pg)
    assert cleanup_expired_archives() == 1
    with get_sessionmaker()() as s:
        assert lock_archive(s, mid) is None


def test_import_retry_locks_the_job_row(pg):
    """Two concurrent retries of one failed import: exactly one restarts it."""
    from csdemo.api.db import get_sessionmaker
    from csdemo.importer.models import ImportJob
    from csdemo.importer.service import get_or_create_job

    job, _ = get_or_create_job("76561198000000001", "url", "url:x/a.dem")
    with get_sessionmaker()() as s:
        s.get(ImportJob, job.id).status = "failed"
        s.commit()
    results = []
    with get_sessionmaker()() as s:
        s.get(ImportJob, job.id, with_for_update=True)  # hold the row like a first retry in progress
        th = threading.Thread(target=lambda: results.append(get_or_create_job("76561198000000002", "url", "url:x/a.dem")[1]))
        th.start()
        time.sleep(1.0)
        assert th.is_alive(), "the retry did not wait for the row lock"
        s.get(ImportJob, job.id).status = "pending"  # the first retry restarts it
        s.commit()
    th.join(10)
    assert results == [False]
