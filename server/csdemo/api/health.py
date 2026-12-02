"""GET /api/health: database, Redis, free disk space and the last Postgres backup.

Public (the Docker healthcheck and Cloudflare probes call it without a session),
so anonymous callers only get the overall state and per-check ok flags; the
admin (session cookie) also gets the details (paths, free space, backup file).
Status codes: 200 for "ok"/"warn", 503 when the database or Redis is down.
"""

from __future__ import annotations

import asyncio
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from csdemo import queue

from .auth import SESSION_COOKIE, read_session
from .config import get_settings
from .db import get_engine

router = APIRouter(prefix="/api", tags=["health"])

BACKUP_GLOB = "csdemo_*.dump"


def _is_admin(request: Request) -> bool:
    s = get_settings()
    if s.auth_disabled:
        return True
    token = request.cookies.get(SESSION_COOKIE)
    if not token or not s.session_secret or not s.admin_steamid.strip():
        return False
    try:
        sid = read_session(token)  # also checks server-side revocation (DB)
    except Exception:  # noqa: BLE001 - DB down: health must still answer, just without details
        return False
    return sid is not None and sid == s.admin_steamid.strip()


def _check_db() -> dict:
    t0 = time.monotonic()
    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        return {"ok": True, "latency_ms": round((time.monotonic() - t0) * 1000, 1)}
    except Exception as e:  # noqa: BLE001 - reported, not raised
        return {"ok": False, "error": f"{e.__class__.__name__}: {str(e)[:200]}"}


async def _check_redis() -> dict:
    if not queue.enabled():
        return {"ok": True, "configured": False}
    t0 = time.monotonic()
    try:
        pool = await queue.get_pool()
        await asyncio.wait_for(pool.ping(), timeout=3)
        return {"ok": True, "configured": True, "latency_ms": round((time.monotonic() - t0) * 1000, 1)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "configured": True, "error": f"{e.__class__.__name__}: {str(e)[:200]}"}


def _disk(path: Path, min_free_gb: float) -> dict:
    try:
        u = shutil.disk_usage(path)
    except OSError as e:
        return {"ok": False, "path": str(path), "error": str(e)}
    free_gb = u.free / 1024**3
    return {
        "ok": free_gb >= min_free_gb,
        "path": str(path),
        "free_gb": round(free_gb, 1),
        "total_gb": round(u.total / 1024**3, 1),
        "used_pct": round(100 * (u.total - u.free) / u.total, 1) if u.total else None,
    }


def last_backup(backup_dir: Path | None) -> dict:
    s = get_settings()
    if backup_dir is None:
        return {"ok": False, "configured": False}
    try:
        files = [p for p in backup_dir.glob(BACKUP_GLOB) if p.is_file()]
    except OSError as e:
        return {"ok": False, "configured": True, "error": str(e)}
    if not files:
        return {"ok": False, "configured": True, "last_at": None}
    newest = max(files, key=lambda p: p.stat().st_mtime)
    st = newest.stat()
    age_h = (time.time() - st.st_mtime) / 3600
    return {
        "ok": age_h <= s.backup_max_age_hours,
        "configured": True,
        "last_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
        "age_hours": round(age_h, 1),
        "file": newest.name,
        "size_mb": round(st.st_size / 1024**2, 1),
        "count": len(files),
    }


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    s = get_settings()
    db = await asyncio.to_thread(_check_db)
    redis = await _check_redis()
    disks = {}
    for name, path in (("data", s.data_dir), ("archive", s.archive_dir), ("clips", s.clips_dir)):
        disks[name] = _disk(path, s.health_min_free_gb)
    if s.backup_dir is not None:
        disks["backup"] = _disk(s.backup_dir, s.health_min_free_gb)
    backup = await asyncio.to_thread(last_backup, s.backup_dir)

    critical = db["ok"] and redis["ok"]
    warn = not all(d["ok"] for d in disks.values()) or not backup["ok"]
    status = "fail" if not critical else ("warn" if warn else "ok")
    body: dict = {"ok": critical, "status": status}
    if _is_admin(request):
        body["checks"] = {"db": db, "redis": redis, "disk": disks, "backup": backup}
        body["time"] = datetime.now(timezone.utc).isoformat()
    else:
        body["checks"] = {
            "db": {"ok": db["ok"]}, "redis": {"ok": redis["ok"]},
            "disk": {"ok": all(d["ok"] for d in disks.values())}, "backup": {"ok": backup["ok"]},
        }  # fmt: skip
    return JSONResponse(body, status_code=200 if critical else 503, headers={"Cache-Control": "no-store"})
