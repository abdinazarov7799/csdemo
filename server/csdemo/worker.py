"""arq worker for the ``csdemo:parse`` queue (compose service ``worker``).

    arq csdemo.worker.WorkerSettings

Jobs: parse_match (demo -> DB, replaces the phase-1 FastAPI background task),
prepare_clips (player slots, then hands clips to the video queue), and cron
jobs for demo-archive retention and stuck clips.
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

log = logging.getLogger("csdemo.worker")


async def parse_match(ctx, match_id: int) -> None:
    await asyncio.to_thread(process_match, match_id)


async def prepare_clips(ctx, match_id: int) -> list[int]:
    ready = await asyncio.to_thread(service.prepare_clips, match_id)
    for cid in ready:
        await queue.enqueue_record(cid)
    return ready


async def cleanup_archives(ctx) -> int:
    n = await asyncio.to_thread(cleanup_expired_archives)
    if n:
        log.info("deleted %s expired archived demos", n)
    return n


async def housekeeping(ctx) -> None:
    failed = await asyncio.to_thread(service.fail_stale_clips)
    if failed:
        log.warning("clips timed out: %s", failed)
    for mid in await asyncio.to_thread(service.unprepared_matches):
        await queue.enqueue_prepare(mid)
    for cid in await asyncio.to_thread(service.orphaned_queued_clips):
        await queue.enqueue_record(cid)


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
    ]
    cron_jobs = [
        cron(cleanup_archives, hour={4}, minute={15}, run_at_startup=True),
        cron(housekeeping, minute=set(range(0, 60, 5))),
    ]
    on_startup = startup
    on_shutdown = shutdown
    # Parsing is CPU/RAM heavy (a 300 MB demo needs a few GB); keep it small.
    max_jobs = 2
    redis_settings = queue.redis_settings() if queue.enabled() else None
