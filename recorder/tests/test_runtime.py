"""Guard, process ownership, FakeRecorder backend and the runner (Linux, no CS2)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from csdemo_recorder.config import RecorderSettings
from csdemo_recorder.guard import account_id, busy_reason
from csdemo_recorder.media import mp4_complete, probe
from csdemo_recorder.procs import ProcessRegistry
from csdemo_recorder.runner import NotNow, Recorder

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")


def settings(tmp_path: Path, **kw) -> RecorderSettings:
    base = dict(
        backend="fake", api_url="http://unused", token="t", work_dir=tmp_path / "work",
        demo_cache_dir=tmp_path / "demos", clip_dir=tmp_path / "clips", min_free_gb=0.01,
        encoder="auto", fake_max_seconds=1.0, ffmpeg_exe="ffmpeg", ffprobe_exe="ffprobe",
    )  # fmt: skip
    base.update(kw)
    return RecorderSettings(_env_file=None, **base)


@pytest.fixture
def fake_cs2(tmp_path):
    """A process named cs2.exe that the recorder did not start (the owner playing)."""
    exe = tmp_path / "cs2.exe"
    shutil.copy(shutil.which("sleep"), exe)
    p = subprocess.Popen([str(exe), "60"])
    for _ in range(50):
        if psutil.Process(p.pid).name() == "cs2.exe":
            break
        time.sleep(0.05)
    yield p
    p.kill()
    p.wait()


def test_account_id():
    assert account_id("76561198000000001") == 39734273
    assert account_id("39734273") == 39734273
    assert account_id("x") is None


def test_guard_waits_for_owner_and_never_kills(tmp_path, fake_cs2):
    cfg = settings(tmp_path)
    reg = ProcessRegistry(cfg.state_file)
    reason = busy_reason(cfg, reg)
    assert reason and "cs2.exe is running" in reason and str(fake_cs2.pid) in reason
    assert reg.kill_owned() == []  # not ours -> untouched
    assert fake_cs2.poll() is None
    # a CS2 the recorder started itself does not block it
    reg.add(fake_cs2.pid)
    assert busy_reason(cfg, reg) is None


def test_registry_survives_restart_and_kills_only_own(tmp_path):
    state = tmp_path / "state.json"
    mine = subprocess.Popen(["sleep", "60"])
    other = subprocess.Popen(["sleep", "60"])
    try:
        ProcessRegistry(state).add(mine.pid)
        reg2 = ProcessRegistry(state)  # recorder restarted
        assert reg2.owns(mine.pid) and not reg2.owns(other.pid)
        killed = reg2.kill_owned()
        assert [k.pid for k in killed] == [mine.pid]
        assert mine.wait(timeout=5) is not None
        assert other.poll() is None
        assert ProcessRegistry(state).alive() == []
    finally:
        for p in (mine, other):
            p.kill()
            p.wait()


def test_registry_ignores_reused_pid(tmp_path):
    state = tmp_path / "state.json"
    state.write_text('{"processes": [{"pid": %d, "create_time": 1.0, "name": "cs2.exe"}]}' % psutil.Process().pid)
    reg = ProcessRegistry(state)
    assert not reg.owns(psutil.Process().pid)  # same pid, different create time: not ours
    assert reg.kill_owned() == []


class StubApi:
    def __init__(self, batch: dict | None, demo: bytes):
        self.batch, self.demo = batch, demo
        self.statuses: list[tuple] = []
        self.uploads: dict[int, tuple[bytes, dict]] = {}

    def claim(self, clip_id):
        b, self.batch = self.batch, None
        return b

    def status(self, clip_id, status, progress=None, note=None, error=None):
        self.statuses.append((clip_id, status, progress, note, error))

    def progress(self, clip_id, status, progress, min_interval=0):
        self.statuses.append((clip_id, status, progress, None, None))

    def download_demo(self, url, dest):
        dest.write_bytes(self.demo)

    def upload(self, clip_id, path, meta):
        self.uploads[clip_id] = (Path(path).read_bytes(), meta)

    def reset(self):
        return []

    def health(self):
        return True

    def check_token(self):
        return None


def demo_bytes() -> bytes:
    import zstandard

    return zstandard.ZstdCompressor().compress(b"PBDEMS2\x00" + b"\x00" * 1000)


def batch_json(fps=60, w=1280, h=720, clips=None):
    return {
        "match_id": 3, "map": "de_mirage", "tickrate": 64, "resolution": f"{h}p", "width": w, "height": h, "fps": fps,
        "demo": {"url": "/api/internal/demos/3", "sha256": None, "size": 0},
        "clips": clips or [
            {"id": 11, "start_tick": 6400, "end_tick": 6528, "steamid": "1", "player_name": "jun1or", "spec_slot": 2,
             "orientation": "horizontal", "round": 4, "kind": "3k"},
            {"id": 12, "start_tick": 1000, "end_tick": 1100, "steamid": "2", "player_name": "Кеny", "spec_slot": None,
             "orientation": "vertical", "round": 1, "kind": "clutch"},
        ],
    }  # fmt: skip


def test_fake_pipeline_records_batch(tmp_path):
    cfg = settings(tmp_path)
    api = StubApi(batch_json(), demo_bytes())
    rec = Recorder(cfg, api=api)
    assert rec.preflight(force=True) == []
    assert rec.encoder == "libx264"  # no NVIDIA GPU in the sandbox -> fallback
    result = rec.handle(11)
    assert result == "match 3: 2/2 clips done"
    assert set(api.uploads) == {11, 12}
    for cid, (w, h) in {11: (1280, 720), 12: (720, 1280)}.items():
        data, meta = api.uploads[cid]
        out = tmp_path / f"{cid}.mp4"
        out.write_bytes(data)
        assert mp4_complete(out)
        info = probe("ffprobe", out)
        assert (info["width"], info["height"]) == (w, h) and (meta["width"], meta["height"]) == (w, h)
        assert info["codec"] == "h264" and info["has_audio"] and info["fps"] == "60/1"
        assert 0.9 < info["duration_s"] < 1.3
    order = [s[0] for s in api.statuses if s[1] == "encoding" and s[2] == 0.92]
    assert order == [12, 11]  # recorded in demo order (start tick), one CS2 run
    assert any(s[1] == "recording" and 0 < (s[2] or 0) < 0.9 for s in api.statuses)
    assert not any(s[1] == "failed" for s in api.statuses)
    # raw files are gone, the demo is cached for the next batch, nothing left running
    assert list((tmp_path / "work").glob("match_*")) == []
    assert len(list((tmp_path / "demos").glob("*.dem"))) == 1
    assert rec.registry.alive() == []


def test_owner_playing_postpones(tmp_path, fake_cs2):
    api = StubApi(batch_json(), demo_bytes())
    rec = Recorder(settings(tmp_path), api=api)
    with pytest.raises(NotNow) as e:
        rec.handle(11)
    assert e.value.defer_s == 300
    assert api.statuses[-1][1] == "queued" and "waiting" in api.statuses[-1][3]
    assert api.batch is not None  # nothing was claimed
    assert fake_cs2.poll() is None


def test_preflight_problems_postpone(tmp_path):
    api = StubApi(batch_json(), demo_bytes())
    rec = Recorder(settings(tmp_path, min_free_gb=10**9), api=api)
    with pytest.raises(NotNow) as e:
        rec.handle(11)
    assert "GB free" in e.value.reason and e.value.defer_s == 900


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows message")
def test_hlae_backend_preflight_on_linux(tmp_path):
    from csdemo_recorder.backends.hlae import HlaeBackend

    cfg = settings(tmp_path, backend="hlae", cs2_exe=tmp_path / "cs2.exe", hlae_exe=tmp_path / "HLAE.exe")
    problems = HlaeBackend(cfg, ProcessRegistry(cfg.state_file)).preflight()
    assert any("Windows only" in p for p in problems)
    assert any("cs2.exe not found" in p for p in problems) and any("HLAE.exe not found" in p for p in problems)
