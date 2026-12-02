"""Client for the csdemo internal recorder API (server/csdemo/api/internal.py)."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

log = logging.getLogger("csdemo_recorder.api")


class ApiError(RuntimeError):
    pass


class ApiClient:
    def __init__(self, base_url: str, token: str, recorder_id: str, timeout: float = 30.0):
        self.recorder_id = recorder_id
        self._c = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(timeout, read=max(timeout, 300.0)),
        )
        self._last_progress: dict[int, float] = {}

    def close(self) -> None:
        self._c.close()

    def _req(self, method: str, url: str, retries: int = 3, **kw) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(retries):
            try:
                r = self._c.request(method, url, **kw)
            except httpx.TransportError as e:  # API restarting etc.
                last = e
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code >= 500 and attempt + 1 < retries:
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise ApiError(f"{method} {url}: {r.status_code} {r.text[:300]}")
            return r
        raise ApiError(f"{method} {url}: {last}")

    # ------------------------------------------------------------------ calls
    def health(self) -> bool:
        return self._req("GET", "/api/health").json().get("ok") is True

    def check_token(self) -> None:
        self._req("POST", "/api/internal/recorder/claim", json={"clip_id": 0, "recorder_id": self.recorder_id})

    def claim(self, clip_id: int) -> dict | None:
        r = self._req("POST", "/api/internal/recorder/claim", json={"clip_id": clip_id, "recorder_id": self.recorder_id})
        return r.json().get("batch")

    def reset(self) -> list[int]:
        return self._req("POST", "/api/internal/recorder/reset", json={"recorder_id": self.recorder_id}).json()["requeued"]

    def status(self, clip_id: int, status: str, progress: float | None = None, note: str | None = None,
               error: str | None = None) -> None:  # fmt: skip
        body = {"status": status, "progress": progress, "note": note, "error": error, "recorder_id": self.recorder_id}
        try:
            self._req("POST", f"/api/internal/clips/{clip_id}/status", json=body)
        except ApiError as e:
            log.warning("status update for clip %s failed: %s", clip_id, e)

    def progress(self, clip_id: int, status: str, progress: float, min_interval: float = 2.0) -> None:
        """Rate-limited progress report."""
        now = time.monotonic()
        if now - self._last_progress.get(clip_id, 0) < min_interval and progress < 1.0:
            return
        self._last_progress[clip_id] = now
        self.status(clip_id, status, progress=round(min(max(progress, 0.0), 1.0), 4))

    def download_demo(self, url: str, dest: Path) -> None:
        tmp = dest.with_name(dest.name + ".part")
        with self._c.stream("GET", url) as r:
            if r.status_code != 200:
                raise ApiError(f"GET {url}: {r.status_code}")
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        tmp.replace(dest)

    def upload(self, clip_id: int, path: Path, meta: dict) -> dict:
        def body():
            with open(path, "rb") as f:
                while chunk := f.read(1 << 20):
                    yield chunk

        params = {k: v for k, v in meta.items() if v is not None}
        headers = {"Content-Type": "video/mp4", "Content-Length": str(path.stat().st_size)}
        return self._req("PUT", f"/api/internal/clips/{clip_id}/file", params=params, content=body(),
                         headers=headers, retries=1).json()  # fmt: skip

    def register(self, clip_id: int, file_name: str, meta: dict) -> dict:
        return self._req("POST", f"/api/internal/clips/{clip_id}/register", json={"file_name": file_name, **meta}).json()
