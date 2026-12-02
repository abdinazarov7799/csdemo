"""Single entry point for "parse this match later".

Phase 1 parses in-process.  At merge time with the Redis/arq queue (phase 2),
repoint ``enqueue_parse`` to enqueue the job instead; callers stay unchanged.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor

from .ingest import process_match

# One worker: parses are CPU/RAM heavy, run them one at a time.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="parse")


def enqueue_parse(match_id: int) -> Future:
    return _executor.submit(process_match, match_id)
