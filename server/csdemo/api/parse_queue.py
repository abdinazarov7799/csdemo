"""Single entry point for "parse this match later" from synchronous code.

With ``CSDEMO_REDIS_URL`` set the match goes to the arq ``csdemo:parse`` queue
(consumed by the ``worker`` service, see csdemo.worker); without it, it is
parsed in-process on one background thread (tests, quick local dev).
Async code (the API's upload route) may call ``csdemo.queue.enqueue_parse``
directly; both use the same deterministic job id ``parse:<match_id>``.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future, ThreadPoolExecutor

from csdemo import queue

from .ingest import process_match

# One worker: parses are CPU/RAM heavy, run them one at a time.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="parse")


def _run(coro_fn) -> None:
    """Run an async enqueue from sync code, also when called on a loop thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(coro_fn())
        return
    err: list[BaseException] = []

    def target():
        try:
            asyncio.run(coro_fn())
        except BaseException as e:  # noqa: BLE001
            err.append(e)

    t = threading.Thread(target=target, name="enqueue-parse")
    t.start()
    t.join()
    if err:
        raise err[0]


def enqueue_parse(match_id: int) -> Future | None:
    if queue.enabled():
        _run(lambda: queue.enqueue_parse_once(match_id))
        return None
    return _executor.submit(process_match, match_id)
