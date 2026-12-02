"""Import jobs: resolve (share code -> demo URL), download, hand to the parser."""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from csdemo.api import parse_queue
from csdemo.api.config import get_settings
from csdemo.api.db import get_sessionmaker
from csdemo.api.models import Match, utcnow
from csdemo.decompress import sniff

from . import crypto, sharecode
from .config import get_import_settings
from .download import CheckedUrl, DemoGone, DownloadError, check_url, download, filename_from_url
from .models import ImportJob, SteamImportSettings
from .steam import SteamApiError, SteamGcClient, SteamGcError, next_share_code

log = logging.getLogger("csdemo.importer")

# Downloads run here, never behind a parse: FACEIT links expire after ~5 minutes.
_download_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="import-dl")
_owner_locks: dict[str, threading.Lock] = {}
_owner_locks_guard = threading.Lock()

VALVE_FILE_RE = re.compile(r"/730/0*(\d+)_\d+\.dem(?:\.bz2)?$")
FACEIT_ROOM_RE = re.compile(r"^[0-9]+-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)

ACTIVE = ("pending", "resolving", "downloading")


def submit(fn, *args) -> None:
    """Run ``fn`` in the download pool (tests replace this to run inline)."""
    _download_pool.submit(_guard, fn, *args)


def _guard(fn, *args) -> None:
    try:
        fn(*args)
    except Exception:  # noqa: BLE001
        log.exception("import task %s failed", getattr(fn, "__name__", fn))


def _owner_lock(owner: str) -> threading.Lock:
    with _owner_locks_guard:
        return _owner_locks.setdefault(owner, threading.Lock())


# --------------------------------------------------------------------------- jobs


def job_to_dict(j: ImportJob) -> dict:
    return {
        "id": j.id,
        "source": j.source,
        "status": j.status,
        "error": j.error,
        "share_code": j.share_code,
        "external_id": j.external_id,
        "url": j.url_display,
        "bytes_downloaded": j.bytes_downloaded,
        "meta": j.meta or {},
        "match_id": j.match_id,
        "created_at": j.created_at.isoformat() if j.created_at else None,
        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
    }


def get_or_create_job(owner: str, source: str, dedupe_key: str | None, **fields) -> tuple[ImportJob, bool]:
    """Return (job, created).  An existing non-failed job with the same dedupe key is reused,
    so a match shared by several friends (or clicked twice) is imported once."""
    Session = get_sessionmaker()
    with Session() as s:
        if dedupe_key:
            # Row lock: two concurrent retries of the same failed import must not both restart it.
            existing = s.scalars(select(ImportJob).where(ImportJob.dedupe_key == dedupe_key).with_for_update()).first()
            if existing is not None:
                if existing.status != "failed":
                    return existing, False  # the session closes (ends the transaction) on return
                # Retry a failed import. The job keeps its original owner (and source): a
                # friend retrying the same match must not take another user's job over.
                existing.status, existing.error = "pending", None
                for k, v in fields.items():
                    setattr(existing, k, v)
                s.commit()
                return existing, True
        job = ImportJob(owner=owner, source=source, dedupe_key=dedupe_key, status="pending", **fields)
        s.add(job)
        try:
            s.commit()
        except IntegrityError:  # concurrent insert of the same match
            s.rollback()
            return s.scalars(select(ImportJob).where(ImportJob.dedupe_key == dedupe_key)).one(), False
        return job, True


def _update_job(job_id: int, **fields) -> None:
    with get_sessionmaker()() as s:
        job = s.get(ImportJob, job_id)
        if job is None:
            return
        for k, v in fields.items():
            setattr(job, k, v)
        s.commit()


def _fail(job_id: int, err: str) -> None:
    log.warning("import job %s failed: %s", job_id, err)
    _update_job(job_id, status="failed", error=err[:2000])


def dedupe_key_for_url(checked: CheckedUrl, faceit_match_id: str | None = None) -> str:
    if faceit_match_id:
        return f"faceit:{faceit_match_id}"
    m = VALVE_FILE_RE.search(checked.path)
    if m and checked.host.endswith(".valve.net"):
        return f"valve:{int(m.group(1))}"
    return f"url:{checked.host}{checked.path}"[:300]


# --------------------------------------------------------------------------- ingest


def ingest_file(path: Path, filename: str, played_at: datetime | None = None) -> tuple[int, str]:
    """Register a downloaded demo as a Match (dedupe by SHA-256) and enqueue its parse."""
    import hashlib

    sha = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            sha.update(chunk)
    digest = sha.hexdigest()
    with get_sessionmaker()() as s:
        existing = s.scalars(
            select(Match).where(Match.demo_sha256 == digest, Match.status != "failed").order_by(Match.id)
        ).first()
        if existing is not None:
            path.unlink(missing_ok=True)
            return existing.id, existing.status
        match = Match(
            status="queued",
            original_filename=filename[:255],
            demo_sha256=digest,
            upload_path=str(path),
            played_at=played_at,
        )
        s.add(match)
        s.commit()
        mid = match.id
    parse_queue.enqueue_parse(mid)
    return mid, "queued"


def _download_and_ingest(job_id: int, url: str, played_at: datetime | None = None) -> int:
    settings = get_settings()
    checked = check_url(url)
    dest = settings.upload_dir / f"{uuid.uuid4().hex}.upload"
    _update_job(job_id, status="downloading", url_display=checked.display, error=None)
    last = [0.0]

    def progress(n: int) -> None:
        now = time.monotonic()
        if now - last[0] > 2:
            last[0] = now
            _update_job(job_id, bytes_downloaded=n)

    res = download(url, dest, max_bytes=settings.max_upload_mb * 1024 * 1024, on_progress=progress)
    if sniff(dest) == "unknown":
        dest.unlink(missing_ok=True)
        raise DownloadError("downloaded file is not a CS2 demo (.dem/.gz/.bz2/.zst)")
    mid, _ = ingest_file(dest, filename_from_url(checked), played_at)
    _update_job(job_id, status="queued", match_id=mid, bytes_downloaded=res.bytes, error=None)
    log.info("import job %s: %s bytes -> match %s", job_id, res.bytes, mid)
    return mid


def run_url_job(job_id: int, url: str) -> None:
    try:
        _download_and_ingest(job_id, url)
    except (DownloadError, ValueError, OSError) as e:
        _fail(job_id, f"{type(e).__name__}: {e}")


def _played_at(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None


def run_sharecode_job(job_id: int, code: str, gc: SteamGcClient | None = None) -> None:
    """Resolve a share code through steam-gc, then download.  Raises SteamGcError when
    the failure is retryable (the poller then stops and keeps the share code)."""
    gc = gc or SteamGcClient()
    _update_job(job_id, status="resolving", error=None)
    try:
        info = gc.resolve(code)
    except SteamGcError as e:
        _fail(job_id, str(e))
        if e.retry:
            raise
        return
    meta = {k: info.raw.get(k) for k in ("match_time", "game_type", "team_scores", "match_duration", "map")}
    _update_job(job_id, meta=meta, external_id=info.match_id or None)
    if not info.demo_url:
        _fail(job_id, "the Game Coordinator returned no demo URL (demo not available yet or expired)")
        return
    try:
        _download_and_ingest(job_id, info.demo_url, _played_at(info.match_time))
    except DemoGone as e:
        _fail(job_id, f"demo no longer available on Valve's servers: {e}")
    except (DownloadError, ValueError, OSError) as e:
        _fail(job_id, f"{type(e).__name__}: {e}")
        raise SteamGcError(str(e), code="download_failed") from e


def start_sharecode_import(owner: str, code: str, source: str = "sharecode") -> tuple[ImportJob, bool]:
    code = sharecode.normalize(code)
    dec = sharecode.decode(code)
    job, created = get_or_create_job(
        owner, source, f"valve:{dec.match_id}", share_code=code, external_id=str(dec.match_id)
    )
    if created:
        submit(_run_sharecode_job_quiet, job.id, code)
    return job, created


def _run_sharecode_job_quiet(job_id: int, code: str) -> None:
    try:
        run_sharecode_job(job_id, code)
    except SteamGcError:
        pass  # already recorded on the job


def start_url_import(owner: str, url: str, source: str, faceit_match_id: str | None = None) -> tuple[ImportJob, bool]:
    checked = check_url(url)
    if faceit_match_id and not FACEIT_ROOM_RE.match(faceit_match_id):
        faceit_match_id = None
    job, created = get_or_create_job(
        owner,
        source,
        dedupe_key_for_url(checked, faceit_match_id),
        url_display=checked.display,
        external_id=faceit_match_id,
    )
    if created:
        submit(run_url_job, job.id, checked.url)
    return job, created


# --------------------------------------------------------------------------- steam poller


def check_steam_user(owner: str, gc: SteamGcClient | None = None, http: httpx.Client | None = None) -> dict:
    """Walk the user's share-code chain and import every new match.  Returns a summary."""
    lock = _owner_lock(owner)
    if not lock.acquire(blocking=False):
        return {"ok": False, "error": "a check is already running"}
    try:
        return _check_steam_user(owner, gc or SteamGcClient(), http)
    finally:
        lock.release()


def _save_settings(owner: str, **fields) -> None:
    with get_sessionmaker()() as s:
        row = s.scalars(select(SteamImportSettings).where(SteamImportSettings.owner == owner)).first()
        if row is None:
            return
        for k, v in fields.items():
            setattr(row, k, v)
        s.commit()


def _check_steam_user(owner: str, gc: SteamGcClient, http: httpx.Client | None) -> dict:
    cfg = get_import_settings()
    with get_sessionmaker()() as s:
        row = s.scalars(select(SteamImportSettings).where(SteamImportSettings.owner == owner)).first()
        if row is None or not (row.steamid and row.auth_code_enc and row.last_share_code):
            return {"ok": False, "error": "Steam import is not set up"}
        steamid, enc, known, import_known = row.steamid, row.auth_code_enc, row.last_share_code, row.import_known_code
    summary = {"ok": True, "new_codes": 0, "imported": 0, "skipped": 0, "failed": 0, "error": None}
    now = utcnow()

    def finish(error: str | None) -> dict:
        summary["error"] = error
        summary["ok"] = error is None
        _save_settings(owner, last_checked_at=now, last_error=error)
        return summary

    if not cfg.steam_web_api_key:
        return finish("STEAM_WEB_API_KEY is not set on the server")
    try:
        auth_code = crypto.decrypt(enc)
    except (crypto.SecretKeyMissing, ValueError) as e:
        return finish(str(e))

    # 1. walk the share-code chain (paced: Valve rate-limits this endpoint)
    codes: list[str] = [known] if import_known else []
    chain_error = None
    own_http = http is None
    http = http or httpx.Client()
    try:
        cur = known
        while len(codes) < cfg.steam_max_codes_per_run:
            try:
                nxt = next_share_code(http, api_key=cfg.steam_web_api_key, steamid=steamid, auth_code=auth_code,
                                      known_code=cur)  # fmt: skip
            except SteamApiError as e:
                chain_error = str(e)
                break
            if not nxt:
                break
            codes.append(nxt)
            cur = nxt
            time.sleep(cfg.steam_api_delay_s)
    finally:
        if own_http:
            http.close()
    summary["new_codes"] = len(codes) - (1 if import_known else 0)

    # 2. resolve + download each match, oldest first; stop at the first retryable failure
    handled = None
    for code in codes:
        dec = sharecode.decode(code)
        job, created = get_or_create_job(owner, "steam", f"valve:{dec.match_id}", share_code=code,
                                         external_id=str(dec.match_id))  # fmt: skip
        if not created:
            summary["skipped"] += 1  # already imported (e.g. shared by a friend)
            handled = code
            continue
        try:
            run_sharecode_job(job.id, code, gc)
        except SteamGcError as e:
            summary["failed"] += 1
            chain_error = chain_error or str(e)
            break
        with get_sessionmaker()() as s:
            status = s.get(ImportJob, job.id).status
        summary["imported" if status == "queued" else "failed"] += 1
        handled = code
    if handled is not None:
        _save_settings(owner, last_share_code=handled, import_known_code=False)
    return finish(chain_error)


class SteamPoller:
    """Periodic background check of every enabled user (in-process thread).

    Only used without the Redis queue; otherwise ``poll_once`` runs as the arq
    cron job ``csdemo.worker.steam_poll``.
    """

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        minutes = get_import_settings().steam_poll_minutes
        if minutes <= 0 or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, args=(minutes * 60,), name="steam-poller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def _loop(self, interval: float) -> None:
        if self._stop.wait(30):  # let the API finish starting
            return
        while not self._stop.is_set():
            try:
                poll_once()
            except Exception:  # noqa: BLE001
                log.exception("steam poll failed")
            self._stop.wait(interval)


def poll_once() -> list[dict]:
    with get_sessionmaker()() as s:
        owners = s.scalars(
            select(SteamImportSettings.owner).where(
                SteamImportSettings.enabled.is_(True),
                SteamImportSettings.auth_code_enc.is_not(None),
                SteamImportSettings.last_share_code.is_not(None),
            )
        ).all()
    results = []
    for owner in owners:
        res = check_steam_user(owner)
        log.info("steam import for %s: %s", owner, res)
        results.append(res)
    return results


poller = SteamPoller()
