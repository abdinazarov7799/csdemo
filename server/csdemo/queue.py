"""Job queues (Redis + arq).

Three queues, each consumed by a different process:

* ``csdemo:parse``  - the ``worker`` compose service (csdemo.worker): demo parsing,
  clip preparation (player slots), archive cleanup.
* ``csdemo:video``  - the Windows recorder (recorder/, ``python -m csdemo_recorder``).
* ``csdemo:bot``    - the ``bot`` compose service: Telegram notifications.

Job function names are part of the contract between these processes, see
``JOB_*`` below. Without ``CSDEMO_REDIS_URL`` the API falls back to running the
parse/prepare steps in-process (tests and quick local dev).
"""

from __future__ import annotations

import logging
import uuid

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from csdemo.api.config import get_settings

log = logging.getLogger("csdemo.queue")

PARSE_QUEUE = "csdemo:parse"
VIDEO_QUEUE = "csdemo:video"
BOT_QUEUE = "csdemo:bot"

JOB_PARSE = "parse_match"  # (match_id)
JOB_PREPARE = "prepare_clips"  # (match_id)
JOB_RECORD = "record_clip"  # (clip_id) – the recorder claims a batch around this clip
JOB_NOTIFY = "notify_clip"  # (clip_id)
JOB_COMPOSE = "compose_render"  # (render job id) - phase 5 montage composition, parse queue

_pool: ArqRedis | None = None


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


def enabled() -> bool:
    return bool(get_settings().redis_url.strip())


async def get_pool() -> ArqRedis:
    global _pool
    if _pool is None:
        _pool = await create_pool(redis_settings())
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.aclose()
        _pool = None


async def enqueue(queue: str, function: str, *args, defer_s: float | None = None, job_id: str | None = None):
    pool = await get_pool()
    job = await pool.enqueue_job(
        function,
        *args,
        _queue_name=queue,
        _job_id=job_id or f"{function}:{args[0] if args else ''}:{uuid.uuid4().hex[:12]}",
        _defer_by=defer_s if defer_s else None,
    )
    log.info("enqueued %s%s on %s", function, args, queue)
    return job


async def enqueue_parse(match_id: int):
    # Deterministic id: a match is never queued twice for parsing at the same time.
    return await enqueue(PARSE_QUEUE, JOB_PARSE, match_id, job_id=f"parse:{match_id}")


async def enqueue_parse_once(match_id: int):
    """enqueue_parse for callers without a long-lived event loop (sync threads):
    uses a short-lived connection instead of the process-wide pool, which is
    bound to the loop that created it."""
    pool = await create_pool(redis_settings())
    try:
        job = await pool.enqueue_job(JOB_PARSE, match_id, _queue_name=PARSE_QUEUE, _job_id=f"parse:{match_id}")
        log.info("enqueued %s(%s) on %s", JOB_PARSE, match_id, PARSE_QUEUE)
        return job
    finally:
        await pool.aclose()


async def enqueue_prepare(match_id: int, defer_s: float | None = None):
    return await enqueue(PARSE_QUEUE, JOB_PREPARE, match_id, defer_s=defer_s)


async def enqueue_record(clip_id: int, defer_s: float | None = None):
    # One job per clip at a time (arq ignores an enqueue while a job with this id
    # is queued or running). Lost/expired jobs are re-enqueued by the parse
    # worker's housekeeping (service.orphaned_queued_clips).
    return await enqueue(VIDEO_QUEUE, JOB_RECORD, clip_id, defer_s=defer_s, job_id=f"record:{clip_id}")


async def enqueue_notify(clip_id: int):
    return await enqueue(BOT_QUEUE, JOB_NOTIFY, clip_id)


async def enqueue_compose(job_id: int, defer_s: float | None = 2.0):
    # Not a fixed job id: every finished segment triggers a check, and compose_job
    # itself makes sure only one of them composes (status recording -> composing).
    return await enqueue(PARSE_QUEUE, JOB_COMPOSE, job_id, defer_s=defer_s)
