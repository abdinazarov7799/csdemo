"""Resumable demo uploads: tus 1.0.0 (core + creation + termination + expiration).

Protocol: https://tus.io/protocols/resumable-upload. Cloudflare (Free/Pro) caps a
request body at 100 MB, so large demos are sent as PATCH chunks of at most
``CSDEMO_TUS_CHUNK_MB`` (50 MB). The web client is tus-js-client; it stores the
upload URL in localStorage and resumes after a network drop or a page reload.

  OPTIONS /api/uploads/        capabilities (no auth needed by the protocol, but
                               the router still requires a session like all /api)
  POST    /api/uploads/        Upload-Length + Upload-Metadata(filename) -> 201 Location
  HEAD    /api/uploads/{id}    -> Upload-Offset / Upload-Length
  PATCH   /api/uploads/{id}    application/offset+octet-stream at Upload-Offset
  DELETE  /api/uploads/{id}    termination
  GET     /api/uploads/{id}    JSON state (csdemo extension: match id once complete)

When the last byte arrives, the file goes through the same intake as POST
/api/demos (validation, sha256 dedupe, enqueue_parse); the PATCH response then
carries ``X-Csdemo-Match-Id`` / ``X-Csdemo-Match-Status``.

Every request is authenticated before any body byte is read (router dependency;
handlers read the raw stream). Unfinished uploads are owned by their creator and
expire after ``CSDEMO_TUS_EXPIRE_HOURS`` of inactivity (worker cron
:func:`cleanup_stale_uploads`).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from csdemo.decompress import sniff

from .auth import User, current_user
from .config import get_settings
from .db import get_db
from .intake import accept_demo, check_filename, sha256_file

log = logging.getLogger("csdemo.uploads")

TUS_VERSION = "1.0.0"
TUS_EXTENSIONS = "creation,termination,expiration"
ID_RE = re.compile(r"^[0-9a-f]{32}$")
LOCK_WAIT_S = 15.0

router = APIRouter(prefix="/api/uploads", tags=["uploads"], dependencies=[Depends(current_user)])

# One PATCH at a time per upload (single api process).
_locks: dict[str, asyncio.Lock] = {}


def _tus_headers(extra: dict | None = None) -> dict:
    h = {"Tus-Resumable": TUS_VERSION, "Cache-Control": "no-store"}
    if extra:
        h.update({k: str(v) for k, v in extra.items()})
    return h


def _tus_error(status: int, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers=_tus_headers())


def _check_version(request: Request) -> None:
    v = request.headers.get("tus-resumable")
    if v != TUS_VERSION:
        raise HTTPException(412, "unsupported Tus-Resumable version",
                            headers={"Tus-Version": TUS_VERSION, "Tus-Resumable": TUS_VERSION})  # fmt: skip


def _max_size() -> int:
    return get_settings().max_upload_mb * 1024 * 1024


def _chunk_max() -> int:
    return get_settings().tus_chunk_mb * 1024 * 1024


def _paths(upload_id: str) -> tuple[Path, Path]:
    if not ID_RE.match(upload_id):
        raise _tus_error(404, "upload not found")
    d = get_settings().tus_dir
    return d / f"{upload_id}.part", d / f"{upload_id}.json"


def _load(upload_id: str, user: User) -> tuple[dict, Path, Path]:
    part, meta_path = _paths(upload_id)
    try:
        meta = json.loads(meta_path.read_text())
    except (FileNotFoundError, ValueError):
        raise _tus_error(404, "upload not found") from None
    if meta.get("owner") != _owner(user) and not user.is_admin:
        raise _tus_error(404, "upload not found")
    return meta, part, meta_path


def _save(meta_path: Path, meta: dict) -> None:
    tmp = meta_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta))
    os.replace(tmp, meta_path)


def _owner(user: User) -> str:
    return user.steamid or "anonymous"


def _expires(meta_path: Path, part: Path) -> str:
    last = max((p.stat().st_mtime for p in (meta_path, part) if p.exists()), default=time.time())
    exp = datetime.fromtimestamp(last, timezone.utc) + timedelta(hours=get_settings().tus_expire_hours)
    return format_datetime(exp, usegmt=True)


def parse_metadata(header: str | None) -> dict[str, str]:
    """Upload-Metadata: comma separated ``key base64value`` pairs."""
    out: dict[str, str] = {}
    for item in (header or "").split(","):
        item = item.strip()
        if not item:
            continue
        key, _, val = item.partition(" ")
        try:
            out[key] = base64.b64decode(val.strip(), validate=True).decode("utf-8") if val.strip() else ""
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, f"bad Upload-Metadata value for {key!r}") from None
    return out


def _open_uploads(owner: str) -> int:
    d = get_settings().tus_dir
    n = 0
    for p in d.glob("*.json"):
        try:
            m = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if m.get("owner") == owner and not m.get("match_id"):
            n += 1
    return n


@router.get("/_auth", status_code=204)
def auth_check() -> Response:
    """204 with a valid session, else 401 (router dependency).

    nginx calls it via ``auth_request`` before it accepts an upload body, so an
    anonymous client is turned away without sending (or nginx buffering) a byte.
    """
    return Response(status_code=204)


@router.options("/")
@router.options("/{upload_id}")
def options(upload_id: str | None = None) -> Response:
    return Response(status_code=204, headers=_tus_headers({
        "Tus-Version": TUS_VERSION, "Tus-Extension": TUS_EXTENSIONS, "Tus-Max-Size": _max_size(),
        "X-Csdemo-Chunk-Max": _chunk_max(),
    }))  # fmt: skip


@router.post("/", status_code=201)
async def create_upload(request: Request, user: User = Depends(current_user)) -> Response:
    _check_version(request)
    s = get_settings()
    if request.headers.get("upload-defer-length"):
        raise _tus_error(400, "Upload-Defer-Length is not supported")
    try:
        length = int(request.headers.get("upload-length", ""))
    except ValueError:
        raise _tus_error(400, "Upload-Length header required") from None
    if length <= 0:
        raise _tus_error(400, "empty file")
    if length > _max_size():
        raise _tus_error(413, f"file larger than {s.max_upload_mb} MB")
    if int(request.headers.get("content-length") or 0) > 0:
        raise _tus_error(400, "creation-with-upload is not supported; send the data with PATCH")
    meta_in = parse_metadata(request.headers.get("upload-metadata"))
    fname = check_filename(meta_in.get("filename") or meta_in.get("name"))
    owner = _owner(user)
    if _open_uploads(owner) >= s.tus_max_open_per_user:
        raise _tus_error(429, f"too many unfinished uploads (max {s.tus_max_open_per_user}); finish or cancel one")
    s.tus_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(s.tus_dir).free
    if free - length < s.upload_min_free_mb * 1024 * 1024:
        raise _tus_error(507, "not enough free disk space for this upload")

    upload_id = uuid.uuid4().hex
    part, meta_path = _paths(upload_id)
    part.touch()
    now = datetime.now(timezone.utc).isoformat()
    _save(meta_path, {"id": upload_id, "owner": owner, "length": length, "filename": fname,
                      "created_at": now, "match_id": None, "status": "uploading"})  # fmt: skip
    log.info("upload %s created by %s: %s (%d bytes)", upload_id, owner, fname, length)
    return Response(status_code=201, headers=_tus_headers({
        "Location": f"/api/uploads/{upload_id}", "Upload-Offset": 0, "Upload-Expires": _expires(meta_path, part),
    }))  # fmt: skip


def _state_headers(meta: dict, part: Path, meta_path: Path) -> dict:
    offset = part.stat().st_size if part.exists() else meta["length"]
    h = {"Upload-Offset": offset, "Upload-Length": meta["length"]}
    if meta.get("match_id"):
        h["X-Csdemo-Match-Id"] = meta["match_id"]
        h["X-Csdemo-Match-Status"] = meta.get("status") or "queued"
    else:
        h["Upload-Expires"] = _expires(meta_path, part)
    return h


@router.head("/{upload_id}")
def head_upload(upload_id: str, request: Request, user: User = Depends(current_user)) -> Response:
    _check_version(request)
    meta, part, meta_path = _load(upload_id, user)
    return Response(status_code=200, headers=_tus_headers(_state_headers(meta, part, meta_path)))


@router.get("/{upload_id}")
def get_upload(upload_id: str, user: User = Depends(current_user)) -> dict:
    meta, part, _ = _load(upload_id, user)
    offset = part.stat().st_size if part.exists() else meta["length"]
    return {"id": upload_id, "filename": meta["filename"], "length": meta["length"], "offset": offset,
            "match_id": meta.get("match_id"), "status": meta.get("status")}  # fmt: skip


@router.patch("/{upload_id}")
async def patch_upload(
    upload_id: str,
    request: Request,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> Response:
    _check_version(request)
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/offset+octet-stream":
        raise _tus_error(415, "Content-Type must be application/offset+octet-stream")
    meta, part, meta_path = _load(upload_id, user)
    try:
        offset = int(request.headers.get("upload-offset", ""))
    except ValueError:
        raise _tus_error(400, "Upload-Offset header required") from None
    clen = request.headers.get("content-length")
    if clen is not None and int(clen) > _chunk_max():
        raise _tus_error(413, f"chunk larger than {get_settings().tus_chunk_mb} MB")

    lock = _locks.setdefault(upload_id, asyncio.Lock())
    # A client that lost its connection (or reloaded the page) resumes while the
    # server may still be finishing the old PATCH: wait for it briefly instead of
    # bouncing the client in a tight HEAD/PATCH loop.
    try:
        await asyncio.wait_for(lock.acquire(), timeout=LOCK_WAIT_S)
    except TimeoutError:
        raise _tus_error(423, "another request is still writing this upload") from None
    try:
        meta, part, meta_path = _load(upload_id, user)  # may have changed while waiting
        if meta.get("match_id"):
            # Already complete (e.g. the client missed the last response).
            return Response(status_code=204, headers=_tus_headers(_state_headers(meta, part, meta_path)))
        current = part.stat().st_size
        if offset != current:
            raise _tus_error(409, f"Upload-Offset mismatch (server has {current})")
        length = meta["length"]
        written = 0
        try:
            with open(part, "r+b") as out:
                out.seek(offset)
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > _chunk_max():
                        raise _tus_error(413, f"chunk larger than {get_settings().tus_chunk_mb} MB")
                    if offset + written > length:
                        raise _tus_error(400, "data beyond Upload-Length")
                    out.write(chunk)
        except Exception as e:
            # Keep what was written (a client disconnect mid-chunk is normal: the
            # client asks HEAD for the offset and resumes from there), except for
            # protocol violations, which roll back to the start of the chunk.
            if isinstance(e, HTTPException):
                with open(part, "r+b") as f:
                    f.truncate(offset)
                raise
            log.info("upload %s: chunk interrupted at %d (+%d bytes): %s", upload_id, offset, written,
                     e.__class__.__name__)  # fmt: skip
            if isinstance(e, ClientDisconnect):
                # Nobody reads this response; the client resumes via HEAD.
                return Response(status_code=204, headers=_tus_headers({"Upload-Offset": offset + written}))
            raise
        new_offset = offset + written
        if offset < 8 <= new_offset and sniff(part) == "unknown":
            await _terminate(part, meta_path, upload_id)
            raise _tus_error(400, "not a CS2 demo or a supported compressed demo")

        headers = {"Upload-Offset": new_offset}
        if new_offset == length:
            s = get_settings()
            dest = s.upload_dir / f"{upload_id}.upload"
            os.replace(part, dest)
            digest = await asyncio.to_thread(sha256_file, dest)
            try:
                res = await accept_demo(db, dest, meta["filename"], digest, background)
            except HTTPException:
                meta_path.unlink(missing_ok=True)
                raise
            meta.update(match_id=res["match_id"], status=res["status"], sha256=digest,
                        completed_at=datetime.now(timezone.utc).isoformat())  # fmt: skip
            _save(meta_path, meta)
            headers.update({"X-Csdemo-Match-Id": res["match_id"], "X-Csdemo-Match-Status": res["status"]})
            log.info("upload %s complete -> match %s (%s)", upload_id, res["match_id"], res["status"])
        else:
            os.utime(meta_path)
            headers["Upload-Expires"] = _expires(meta_path, part)
    finally:
        lock.release()
    if new_offset == length:
        _locks.pop(upload_id, None)
    return Response(status_code=204, headers=_tus_headers(headers))


async def _terminate(part: Path, meta_path: Path, upload_id: str) -> None:
    part.unlink(missing_ok=True)
    meta_path.unlink(missing_ok=True)
    _locks.pop(upload_id, None)


@router.delete("/{upload_id}")
async def delete_upload(upload_id: str, request: Request, user: User = Depends(current_user)) -> Response:
    _check_version(request)
    meta, part, meta_path = _load(upload_id, user)
    lock = _locks.get(upload_id)
    if lock is not None and lock.locked():
        raise _tus_error(409, "upload is being written")
    await _terminate(part, meta_path, upload_id)
    return Response(status_code=204, headers=_tus_headers())


def cleanup_stale_uploads(now: float | None = None) -> int:
    """Delete unfinished uploads (and completed-upload records) idle for tus_expire_hours.

    Runs in the worker (cron); the api and the worker share the data volume.
    """
    s = get_settings()
    d = s.tus_dir
    if not d.is_dir():
        return 0
    now = now or time.time()
    max_age = s.tus_expire_hours * 3600
    removed = 0
    for meta_path in d.glob("*.json"):
        part = meta_path.with_suffix(".part")
        try:
            last = max(p.stat().st_mtime for p in (meta_path, part) if p.exists())
        except (OSError, ValueError):
            continue
        if now - last < max_age:
            continue
        part.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        removed += 1
    # .part files whose metadata vanished (crash between writes), and stray tmp files.
    for p in list(d.glob("*.part")) + list(d.glob("*.json.tmp")):
        try:
            if not p.with_suffix("").with_suffix(".json").exists() and now - p.stat().st_mtime >= max_age:
                p.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed
