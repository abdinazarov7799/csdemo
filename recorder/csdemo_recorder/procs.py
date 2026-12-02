"""Processes started by the recorder - the only ones it may ever kill.

Every process the recorder starts (HLAE, the CS2 it launches, ffmpeg) is stored
with its pid *and* create time in a state file, so after a crash/restart the
recorder can clean up its own leftovers without touching anything else (a
reused pid has a different create time). A CS2 started by the owner is never in
this registry and therefore never killed.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

import psutil

log = logging.getLogger("csdemo_recorder.procs")


@dataclass(frozen=True)
class Owned:
    pid: int
    create_time: float
    name: str


class ProcessRegistry:
    def __init__(self, state_file: Path):
        self.state_file = Path(state_file)
        self._lock = threading.Lock()
        self._owned: dict[int, Owned] = {}
        self._load()

    # ------------------------------------------------------------------ state
    def _load(self) -> None:
        try:
            data = json.loads(self.state_file.read_text())
            for e in data.get("processes", []):
                o = Owned(int(e["pid"]), float(e["create_time"]), str(e.get("name", "")))
                self._owned[o.pid] = o
        except (OSError, ValueError, KeyError):
            pass

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"processes": [asdict(o) for o in self._owned.values()]}))
        os.replace(tmp, self.state_file)

    # ------------------------------------------------------------------ api
    def add(self, pid: int) -> Owned | None:
        try:
            p = psutil.Process(pid)
            o = Owned(pid, p.create_time(), p.name())
        except psutil.Error:
            return None
        with self._lock:
            self._owned[pid] = o
            self._save()
        return o

    def discard(self, pid: int) -> None:
        with self._lock:
            if self._owned.pop(pid, None) is not None:
                self._save()

    def _alive(self, o: Owned) -> psutil.Process | None:
        try:
            p = psutil.Process(o.pid)
            if abs(p.create_time() - o.create_time) < 0.01 and p.is_running():
                return p
        except psutil.Error:
            pass
        return None

    def owns(self, pid: int, create_time: float | None = None) -> bool:
        o = self._owned.get(pid)
        if o is None:
            return False
        if create_time is not None and abs(create_time - o.create_time) >= 0.01:
            return False
        return self._alive(o) is not None

    def alive(self) -> list[Owned]:
        return [o for o in list(self._owned.values()) if self._alive(o) is not None]

    def kill_owned(self, timeout: float = 10.0) -> list[Owned]:
        """Kill every still-running owned process and its children (e.g. ffmpeg under our CS2)."""
        killed, procs = [], []
        for o in list(self._owned.values()):
            p = self._alive(o)
            if p is None:
                continue
            try:
                kids = p.children(recursive=True)
            except psutil.Error:
                kids = []
            procs += [p, *kids]
            killed.append(o)
        for p in procs:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(procs, timeout=timeout)
        with self._lock:
            self._owned.clear()
            self._save()
        if killed:
            log.warning("killed own processes: %s", [f"{o.name}:{o.pid}" for o in killed])
        return killed

    def prune(self) -> None:
        with self._lock:
            dead = [pid for pid, o in self._owned.items() if self._alive(o) is None]
            for pid in dead:
                del self._owned[pid]
            if dead:
                self._save()
