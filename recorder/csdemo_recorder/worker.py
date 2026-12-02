"""arq worker on the csdemo:video queue (the server enqueues ``record_clip(clip_id)``)."""

from __future__ import annotations

import asyncio
import logging
import sys

from arq import Retry, func
from arq.connections import RedisSettings
from arq.worker import Worker

from .config import RecorderSettings
from .runner import NotNow, Recorder

log = logging.getLogger("csdemo_recorder.worker")

VIDEO_QUEUE = "csdemo:video"  # must match server/csdemo/queue.py
JOB_RECORD = "record_clip"


async def record_clip(ctx: dict, clip_id: int) -> str:
    rec: Recorder = ctx["recorder"]
    try:
        result = await asyncio.to_thread(rec.handle, clip_id)
    except NotNow as e:
        log.info("clip %s postponed %ss: %s", clip_id, e.defer_s, e.reason)
        raise Retry(defer=e.defer_s) from None
    log.info("clip %s: %s", clip_id, result)
    return result


def make_worker(cfg: RecorderSettings, recorder: Recorder) -> Worker:
    return Worker(
        functions=[func(record_clip, name=JOB_RECORD, timeout=6 * 3600, max_tries=100_000)],
        queue_name=VIDEO_QUEUE,
        redis_settings=RedisSettings.from_dsn(cfg.redis_url),
        ctx={"recorder": recorder},
        max_jobs=1,  # one CS2 at a time
        max_tries=100_000,  # "owner is playing" retries are not failures
        keep_result=0,  # no result key: the server may re-enqueue record:<clip_id> right away
        # asyncio signal handlers are not available on Windows' event loop
        handle_signals=sys.platform != "win32",
        job_completion_wait=0,
        poll_delay=1.0,
    )


async def run(cfg: RecorderSettings) -> None:
    recorder = Recorder(cfg)
    await asyncio.to_thread(recorder.recover)
    problems = await asyncio.to_thread(recorder.preflight, True)
    if problems:
        log.warning("preflight problems (jobs will wait until fixed): %s", problems)
    else:
        log.info("preflight OK, encoder %s, backend %s", recorder.encoder, cfg.backend)
    worker = make_worker(cfg, recorder)
    try:
        await worker.async_run()
    finally:
        await worker.close()
        recorder.api.close()
