"""Glue between the phase-2 clip state machine and render jobs."""

from __future__ import annotations

import asyncio

from sqlalchemy.orm import Session

from csdemo import queue
from csdemo.api.models_clips import Clip
from csdemo.api.models_montage import SEGMENT_KIND


async def segment_finished(db: Session, c: Clip) -> bool:
    """Called when a clip is done or failed. Returns True when it is a montage segment.

    With the job queue the composition runs in the parse worker; without it
    (tests, dev without Redis) it runs here in a thread.
    """
    if c.kind != SEGMENT_KIND:
        return False
    from . import service

    job_id = service.job_of_clip(db, c.id)
    if job_id is None:
        return True
    if queue.enabled():
        await queue.enqueue_compose(job_id)
    else:
        await asyncio.to_thread(service.compose_job, job_id)
    return True
