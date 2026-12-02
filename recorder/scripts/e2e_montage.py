"""Phase 5 driver for e2e_linux.sh (E2E_DRIVER=e2e_montage.py): montage with music, full round, slow motion.

Real demo -> 5 kills of one player in 5 different rounds -> vertical 1080x1920 montage with an
uploaded music track (crossfades, one slow-motion segment, one victim-POV switch) and a full-round
clip -> FakeRecorder -> composition in the worker -> checks with ffprobe -> fake Telegram sendVideo.
"""

import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx

API, TG, E2E = os.environ["API"], os.environ["TG"], Path(os.environ["E2E_DIR"])
c = httpx.Client(base_url=API, timeout=600)
t0 = time.time()
MUSIC_HZ = 1000
PRE_S, POST_S = 2.0, 1.0
XFADE = 0.5


def log(msg: str) -> None:
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)


def wait(pred, what, timeout=2400, every=1.0):
    t = time.time()
    while time.time() - t < timeout:
        v = pred()
        if v:
            return v
        time.sleep(every)
    sys.exit(f"TIMEOUT waiting for {what}")


def ffprobe(path: Path) -> dict:
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                                     capture_output=True, text=True, check=True).stdout)  # fmt: skip


def band_energy(path: Path, hz: int, start: float, dur: float = 1.0) -> float:
    """Share of the spectrum energy within +-30 Hz of ``hz`` (numpy FFT of a mono 8 kHz decode)."""
    import numpy as np

    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", str(path), "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout  # fmt: skip
    a = np.frombuffer(raw, dtype=np.int16).astype(float)
    spec = np.abs(np.fft.rfft(a)) ** 2
    f = np.fft.rfftfreq(len(a), 1 / 8000)
    return float(spec[(f > hz - 30) & (f < hz + 30)].sum() / max(spec.sum(), 1e-9))


# --------------------------------------------------------------------------- demo + telegram
demo = Path(os.environ["DEMO"])
with open(demo, "rb") as f:
    r = c.post("/api/demos", files={"file": (demo.name, f)})
r.raise_for_status()
mid = r.json()["match_id"]
m = wait(lambda: (x := c.get(f"/api/matches/{mid}").json())["status"] in ("parsed", "failed") and x, "parse")
assert m["status"] == "parsed", m
log(f"parsed match {mid}: {m['map']} {m['rounds_total']} rounds, tickrate {m['tickrate']}")
code = c.post("/api/telegram/link-code").json()["code"]
httpx.post(f"{TG}/_updates", json={"chat_id": 555, "text": f"/start {code}"})
wait(lambda: c.get("/api/telegram/status").json()["linked"], "telegram link", timeout=60)
log("telegram chat 555 linked")
tr = m["tickrate"] or 64

# --------------------------------------------------------------------------- choose 5 kills across rounds
kills = c.get("/api/montage/kills", params={"match_id": mid, "limit": 500}).json()["kills"]
by_player: dict[str, dict[int, dict]] = defaultdict(dict)
for k in kills:
    if k["attacker_steamid"] and k["attacker_team"] != k["victim_team"]:
        by_player[k["attacker_steamid"]].setdefault(k["round"], k)
steamid, rounds = max(by_player.items(), key=lambda kv: len(kv[1]))
chosen = [rounds[r] for r in sorted(rounds)[:5]]
assert len(chosen) == 5, "need a player with kills in 5 rounds"
log(f"player {chosen[0]['attacker_name']} ({steamid}): kills in rounds {[k['round'] for k in chosen]}")

# --------------------------------------------------------------------------- music
music_src = E2E / "music.m4a"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={MUSIC_HZ}:sample_rate=44100:duration=40",
                "-c:a", "aac", "-b:a", "128k", str(music_src)], check=True)  # fmt: skip
with open(music_src, "rb") as f:
    r = c.post("/api/montage/music", files={"file": ("my-track.m4a", f)})
assert r.status_code == 201, r.text
music = r.json()
log(f"music uploaded: #{music['id']} {music['format']}/{music['codec']} {music['duration_s']:.1f}s")
bad = c.post("/api/montage/music", files={"file": ("evil.mp3", b"#!/bin/sh\necho not audio\n" * 50)})
assert bad.status_code == 400, bad.text
log(f"fake .mp3 rejected: {bad.json()['detail']}")

# --------------------------------------------------------------------------- montage job
segments, expected = [], 0.0
for i, k in enumerate(chosen):
    eff = {"hud": "deathnotices", "highlight_kills": True}
    if i == 1:
        eff.update(slowmo="all", speed=0.5)  # whole segment at half speed -> twice as long
    if i == 2:
        eff.update(enemy_pov="switch", xray=True)
    if i == 3:
        eff.update(slowmo="kill", speed=0.5)  # 1 s around the kill at half speed -> +1 s
    seg = {"match_id": mid, "steamid": steamid, "start_tick": k["tick"] - int(PRE_S * tr), "end_tick": k["tick"] + int(POST_S * tr),
           "round": k["round"], "kills": [{"tick": k["tick"], "victim_steamid": k["victim_steamid"], "victim_name": k["victim_name"]}],
           "effects": eff}  # fmt: skip
    segments.append(seg)
    base = (seg["end_tick"] - seg["start_tick"]) / tr
    expected += base * 2 if i == 1 else base + 1.0 if i == 3 else base
expected -= XFADE * (len(segments) - 1)
body = {"kind": "montage", "title": "E2E montaj", "resolution": "1080p", "fps": 60, "orientation": "vertical", "framing": "crop",
        "transition": "crossfade", "transition_s": XFADE, "game_volume": 0.6,
        "music": {"music_id": music["id"], "offset_s": 2, "volume": 0.8, "fade_in_s": 1, "fade_out_s": 2}, "segments": segments}  # fmt: skip
r = c.post("/api/montage/jobs", json=body)
assert r.status_code == 201, r.text
job = r.json()
log(f"montage job {job['id']}: {job['segments_total']} segments, expected ≈ {expected:.2f}s")

rnd = chosen[0]["round"]
r = c.post("/api/montage/jobs/round", json={"match_id": mid, "round": rnd, "steamid": steamid, "resolution": "720p", "fps": 60})
assert r.status_code == 201, r.text
rjob = r.json()
rseg = rjob["segments"][0]
round_expected = (rseg["end_tick"] - rseg["start_tick"]) / tr
log(f"full-round job {rjob['id']}: round {rnd}, ticks {rseg['start_tick']}-{rseg['end_tick']} ≈ {round_expected:.1f}s")

last: dict[int, tuple] = {}


def jobs_done():
    out = True
    for jid in (job["id"], rjob["id"]):
        j = c.get(f"/api/montage/jobs/{jid}").json()
        key = (j["status"], round(j["progress"], 1), j["segments_done"])
        if last.get(jid) != key:
            last[jid] = key
            log(f"job {jid}: {j['status']} {j['progress']:.2f} segments {j['segments_done']}/{j['segments_total']} {j['note'] or ''} {j['error'] or ''}")
        if j["status"] == "failed":
            sys.exit(f"job {jid} failed: {j['error']}")
        out = out and j["status"] == "done"
    return out


wait(jobs_done, "jobs done", every=1.0)
job = c.get(f"/api/montage/jobs/{job['id']}").json()
rjob = c.get(f"/api/montage/jobs/{rjob['id']}").json()

# --------------------------------------------------------------------------- checks
seg_durs = [s["duration_s"] for s in job["segments"]]
log(f"segment durations: {[round(d, 2) for d in seg_durs]}")
base1 = (segments[1]["end_tick"] - segments[1]["start_tick"]) / tr
assert abs(seg_durs[1] - 2 * base1) < 0.25, ("slow motion did not scale the segment", seg_durs[1], base1)
assert abs(seg_durs[0] - (segments[0]["end_tick"] - segments[0]["start_tick"]) / tr) < 0.25
assert abs(seg_durs[3] - ((segments[3]["end_tick"] - segments[3]["start_tick"]) / tr + 1.0)) < 0.25
log(f"slow motion: segment 2 is {seg_durs[1]:.2f}s for {base1:.2f}s of game time (x2), segment 4 +1 s around the kill")

out = job["output_clip"]
assert c.get(out["file_url"], headers={"Range": "bytes=0-1023"}).status_code == 206
path = next((E2E / "hdd" / "clips").glob(f"montage_{job['id']}_*.mp4"))
pr = ffprobe(path)
v = next(s for s in pr["streams"] if s["codec_type"] == "video")
a = [s for s in pr["streams"] if s["codec_type"] == "audio"]
dur = float(pr["format"]["duration"])
log(f"montage {path.name}: {v['codec_name']} {v['width']}x{v['height']} {v['avg_frame_rate']} fps, {dur:.2f}s "
    f"(expected {expected:.2f}s), audio={a[0]['codec_name'] if a else None}, {path.stat().st_size / 1e6:.1f} MB")
assert (v["width"], v["height"]) == (1080, 1920) and v["avg_frame_rate"] == "60/1"
assert abs(dur - expected) < 0.35, (dur, expected)
assert a and a[0]["codec_name"] == "aac"
mid_t = dur / 2
e_music = band_energy(path, MUSIC_HZ, mid_t)
seg_file = next((E2E / "hdd" / "clips").glob(f"clip_{job['segments'][0]['clip_id']}.mp4"))
e_seg = band_energy(seg_file, MUSIC_HZ, 1.0)
log(f"music mixed: {MUSIC_HZ} Hz band holds {e_music:.0%} of the montage's audio energy at {mid_t:.1f}s (segment alone: {e_seg:.0%})")
assert e_music > 0.2 and e_seg < 0.05
seg_pr = ffprobe(seg_file)
sv = next(s for s in seg_pr["streams"] if s["codec_type"] == "video")
assert (sv["width"], sv["height"]) == (1080, 1920)
dec = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"], capture_output=True, text=True)
assert dec.returncode == 0 and not dec.stderr, dec.stderr[:300]
# a frame from the middle of the first segment for the report
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1.0", "-i", str(path), "-frames:v", "1", "-vf", "scale=540:-2", str(E2E / "montage_frame.png")], check=True)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "4.5", "-i", str(path), "-frames:v", "1", "-vf", "scale=540:-2", str(E2E / "montage_frame2.png")], check=True)

rpath = next((E2E / "hdd" / "clips").glob(f"montage_{rjob['id']}_*.mp4"))
rpr = ffprobe(rpath)
rv = next(s for s in rpr["streams"] if s["codec_type"] == "video")
rdur = float(rpr["format"]["duration"])
log(f"full round {rpath.name}: {rv['width']}x{rv['height']} {rdur:.2f}s (expected {round_expected:.2f}s)")
assert (rv["width"], rv["height"]) == (1280, 720) and abs(rdur - round_expected) < 0.35

gallery = c.get("/api/clips").json()
assert {g["id"] for g in gallery} == {out["id"], rjob["output_clip"]["id"]}, "segments must stay out of the gallery"
assert {g["kind"] for g in gallery} == {"montage", "round"}


def sent():
    calls = json.loads((E2E / "telegram_calls.json").read_text()) if (E2E / "telegram_calls.json").exists() else []
    vids = [x for x in calls if x["method"] == "sendVideo"]
    return vids if len(vids) >= 2 else None


vids = wait(sent, "telegram sendVideo", timeout=180)
time.sleep(3)
vids = sent()
assert len(vids) == 2, f"expected exactly 2 videos (no segments), got {len(vids)}"
for vv in vids:
    f = next(iter(vv["files"].values()))
    log(f"telegram sendVideo chat={vv['params']['chat_id']} file={f['filename']} {f['size'] / 1e6:.1f} MB "
        f"{vv['params'].get('width')}x{vv['params'].get('height')} caption={vv['params']['caption']!r}")
log(f"E2E MONTAGE OK: vertical montage with music ({dur:.1f}s), full round ({rdur:.1f}s), slow motion, Telegram")
