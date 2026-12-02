"""Per-match parse lock (security review: parse retries vs. a still running parse).

arq's job timeout cancels the ``await`` of ``parse_match`` but cannot stop the
thread doing the work, so a retry could start while the first attempt is still
parsing the same match. Every parse therefore holds this lock:

* with Redis (CSDEMO_REDIS_URL): a redis-py lock with a short TTL that a
  heartbeat thread keeps extending while the parse runs, so it is shared by all
  worker processes and expires quickly if a worker dies;
* always: a per-process lock (also covers runs without Redis).

A second attempt waits a little for the lock (enough for the TTL of a crashed
worker to run out) and otherwise leaves the match to the attempt that holds it.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid

from csdemo.api.config import get_settings

log = logging.getLogger("csdemo.parse_lock")

LOCK_TTL_S = 120
WAIT_S = 2 * LOCK_TTL_S + 10

_local: dict[int, threading.Lock] = {}
_guard = threading.Lock()


def _local_lock(match_id: int) -> threading.Lock:
    with _guard:
        return _local.setdefault(match_id, threading.Lock())


class ParseLock:
    def __init__(self, match_id: int, wait_s: float | None = None, ttl_s: int | None = None):
        self.match_id = match_id
        self.wait_s = WAIT_S if wait_s is None else wait_s
        self.ttl_s = ttl_s or LOCK_TTL_S
        self.token = uuid.uuid4().hex
        self._local = _local_lock(match_id)
        self._redis_lock = None
        self._stop = threading.Event()
        self._beat: threading.Thread | None = None
        self.held = False

    def acquire(self) -> bool:
        deadline = time.monotonic() + self.wait_s
        if not self._local.acquire(timeout=max(self.wait_s, 0)):
            return False
        url = get_settings().redis_url.strip()
        if url:
            try:
                import redis

                client = redis.Redis.from_url(url)
                lk = client.lock(f"csdemo:parse_lock:{self.match_id}", timeout=self.ttl_s, thread_local=False)
                if not lk.acquire(blocking=True, blocking_timeout=max(deadline - time.monotonic(), 0.01), token=self.token):
                    self._local.release()
                    return False
                self._redis_lock = lk
                self._beat = threading.Thread(target=self._heartbeat, name=f"parse-lock-{self.match_id}", daemon=True)
                self._beat.start()
            except Exception:
                self._local.release()
                raise
        self.held = True
        return True

    def _heartbeat(self) -> None:
        while not self._stop.wait(self.ttl_s / 3):
            try:
                self._redis_lock.reacquire()
            except Exception as e:  # noqa: BLE001 - lost the lock (expired or Redis down)
                log.error("match %s: parse lock lost: %s", self.match_id, e)
                return

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        self._stop.set()
        if self._redis_lock is not None:
            try:
                self._redis_lock.release()
            except Exception as e:  # noqa: BLE001 - expired meanwhile
                log.warning("match %s: parse lock release: %s", self.match_id, e)
        self._local.release()

    def __enter__(self) -> ParseLock:
        return self

    def __exit__(self, *exc) -> None:
        self.release()
