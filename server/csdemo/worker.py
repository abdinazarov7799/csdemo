"""arq worker for the ``csdemo:parse`` queue (compose service ``worker``).

    arq csdemo.worker.WorkerSettings

Jobs: parse_match (demo -> DB, replaces the phase-1 FastAPI background task),
prepare_clips (player slots, then hands clips to the video queue), and cron
jobs for demo-archive retention, stuck clips and the Steam auto-import poll.
"""

from __future__ import annotations

import asyncio
import logging

from arq import cron, func

from csdemo import queue
from csdemo.api.config import get_settings
from csdemo.api.db import init_db
from csdemo.api.ingest import process_match
from csdemo.archive import cleanup_expired_archives
from csdemo.clips import service
from csdemo.importer import service as importer
from csdemo.importer.config import get_import_settings
from csdemo.montage import service as montage

log = logging.getLogger("csdemo.worker")


async def parse_match(ctx, match_id: int) -> None:
    # The job timeout cancels this await, not the thread: process_match holds a
    # per-match lock (csdemo.parse_lock) and a unique work file, so a retry can
    # never parse the same match while the first attempt is still running.
    await asyncio.to_thread(process_match, match_id)


async def prepare_clips(ctx, match_id: int) -> list[int]:
    ready = await asyncio.to_thread(service.prepare_clips, match_id)
    for cid in ready:
        await queue.enqueue_record(cid)
    return ready


async def compose_render(ctx, job_id: int) -> int | None:
    """Phase 5: concatenate a render job's recorded segments (+ music) into one clip, then notify."""
    clip_id = await asyncio.to_thread(montage.compose_job, job_id)
    if clip_id is not None:
        await queue.enqueue_notify(clip_id)
    return clip_id


async def cleanup_archives(ctx) -> int:
    n = await asyncio.to_thread(cleanup_expired_archives)
    if n:
        log.info("deleted %s expired archived demos", n)
    return n


async def cleanup_uploads(ctx) -> int:
    """Delete resumable (tus) uploads abandoned for CSDEMO_TUS_EXPIRE_HOURS."""
    from csdemo.api.uploads import cleanup_stale_uploads

    n = await asyncio.to_thread(cleanup_stale_uploads)
    if n:
        log.info("deleted %s abandoned partial uploads", n)
    return n


async def housekeeping(ctx) -> None:
    failed = await asyncio.to_thread(service.fail_stale_clips)
    if failed:
        log.warning("clips timed out: %s", failed)
    overdue = await asyncio.to_thread(service.fail_overdue_queued_clips)
    if overdue:
        log.warning("clips waited too long in the queue and failed: %s", overdue)
    for mid in await asyncio.to_thread(service.unprepared_matches):
        await queue.enqueue_prepare(mid)
    for cid in await asyncio.to_thread(service.orphaned_queued_clips):
        await queue.enqueue_record(cid)
    for jid in await asyncio.to_thread(montage.jobs_ready_to_compose):
        await queue.enqueue_compose(jid, defer_s=None)


STEAM_POLL_KEY = "csdemo:steam_poll:last"


async def steam_poll(ctx) -> list[dict] | None:
    """Phase 3 Steam auto-import, every CSDEMO_STEAM_POLL_MINUTES (0 = off).

    The cron fires every minute; a Redis key with that TTL makes it run once per
    interval, also with several workers or after a restart.
    """
    minutes = get_import_settings().steam_poll_minutes
    if minutes <= 0:
        return None
    if not await ctx["redis"].set(STEAM_POLL_KEY, "1", ex=max(int(minutes * 60), 60), nx=True):
        return None
    return await asyncio.to_thread(importer.poll_once)


async def startup(ctx) -> None:
    pkg = logging.getLogger("csdemo")
    if not pkg.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        pkg.addHandler(h)
        pkg.setLevel(logging.INFO)
    get_settings().upload_dir.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(init_db)


async def shutdown(ctx) -> None:
    await queue.close_pool()


class WorkerSettings:
    queue_name = queue.PARSE_QUEUE
    functions = [
        func(parse_match, name=queue.JOB_PARSE, keep_result=0, timeout=3600, max_tries=2),
        func(prepare_clips, name=queue.JOB_PREPARE, keep_result=0, timeout=1800, max_tries=3),
        func(compose_render, name=queue.JOB_COMPOSE, keep_result=0, timeout=3600, max_tries=2),
    ]
    cron_jobs = [
        cron(cleanup_archives, hour={4}, minute={15}, run_at_startup=True),
        cron(housekeeping, minute=set(range(0, 60, 5))),
        cron(cleanup_uploads, minute={20}, run_at_startup=True),
        cron(steam_poll, second={30}, timeout=1800),
    ]
    on_startup = startup
    on_shutdown = shutdown
    # Parsing is CPU/RAM heavy (a 300 MB demo needs a few GB); keep it small.
    max_jobs = 2
    redis_settings = queue.redis_settings() if queue.enabled() else None
