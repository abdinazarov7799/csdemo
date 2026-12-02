"""Driver for e2e_linux.sh: talks to the running stack like the web UI and a Telegram user would."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

API, TG, E2E = os.environ["API"], os.environ["TG"], Path(os.environ["E2E_DIR"])
N = int(os.environ.get("CLIPS", "3"))
c = httpx.Client(base_url=API, timeout=600)


def wait(pred, what, timeout=1800, every=1.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = pred()
        if v:
            return v
        time.sleep(every)
    sys.exit(f"TIMEOUT waiting for {what}")


t0 = time.time()
demo = Path(os.environ["DEMO"])
with open(demo, "rb") as f:
    r = c.post("/api/demos", files={"file": (demo.name, f)})
r.raise_for_status()
mid = r.json()["match_id"]
print(f"[{time.time()-t0:6.1f}s] uploaded {demo.name} -> match {mid} ({r.json()['status']})")
m = wait(lambda: (x := c.get(f"/api/matches/{mid}").json())["status"] in ("parsed", "failed") and x, "parse")
assert m["status"] == "parsed", m
info = c.get(f"/api/matches/{mid}/clip-info").json()
print(f"[{time.time()-t0:6.1f}s] parsed: {m['map']} {m['rounds_total']} rounds, {len(m['highlights'])} highlights, demo archived={info['demo_available']}")
assert info["demo_available"]

# link Telegram: web gives a code, the user sends /start <code> to the bot
code = c.post("/api/telegram/link-code").json()["code"]
httpx.post(f"{TG}/_updates", json={"chat_id": 555, "text": f"/start {code}"})
wait(lambda: c.get("/api/telegram/status").json()["linked"], "telegram link", timeout=60)
print(f"[{time.time()-t0:6.1f}s] telegram chat 555 linked")

hls = m["highlights"][:N]
ids = []
for h in hls:
    r = c.post(f"/api/highlights/{h['id']}/clip", json={"resolution": "1080p", "fps": 60})
    assert r.status_code == 201, r.text
    ids.append(r.json()["id"])
    print(f"  clip {ids[-1]}: {h['kind']} {h['player_name']} round {h['round']} ticks {h['start_tick']}-{h['end_tick']}")

last = {}
def all_done():
    out = True
    for cid in ids:
        x = c.get(f"/api/clips/{cid}").json()
        key = (x["status"], round(x["progress"], 1))
        if last.get(cid) != key:
            last[cid] = key
            print(f"[{time.time()-t0:6.1f}s] clip {cid}: {x['status']} {x['progress']:.2f} {x['note'] or ''} {x['error'] or ''}")
        if x["status"] == "failed":
            sys.exit(f"clip {cid} failed: {x['error']}")
        out = out and x["status"] == "done"
    return out
wait(all_done, "clips done", every=0.5)

clips = [c.get(f"/api/clips/{cid}").json() for cid in ids]
for x in clips:
    path = E2E / "hdd" / "clips" / f"clip_{x['id']}.mp4"
    pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                                   capture_output=True, text=True, check=True).stdout)
    v = next(s for s in pr["streams"] if s["codec_type"] == "video")
    a = [s for s in pr["streams"] if s["codec_type"] == "audio"]
    dec = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"], capture_output=True, text=True)
    rng = c.get(x["file_url"], headers={"Range": "bytes=0-1023"})
    print(f"  {path.name}: {v['codec_name']} {v['width']}x{v['height']} {v['avg_frame_rate']} fps, "
          f"{float(pr['format']['duration']):.2f}s, audio={a[0]['codec_name'] if a else None}, "
          f"{path.stat().st_size/1e6:.1f} MB, full decode {'OK' if dec.returncode == 0 and not dec.stderr else 'ERR ' + dec.stderr[:200]}, "
          f"range GET {rng.status_code}")
    assert (v["width"], v["height"]) == (1920, 1080) and dec.returncode == 0 and rng.status_code == 206
    expect = (x["end_tick"] - x["start_tick"]) / 64
    if not os.environ.get("E2E_FAKE_MAX_SECONDS"):
        assert abs(float(pr["format"]["duration"]) - expect) < 0.2, (expect, pr["format"]["duration"])

def sent():
    calls = json.loads((E2E / "telegram_calls.json").read_text()) if (E2E / "telegram_calls.json").exists() else []
    vids = [x for x in calls if x["method"] == "sendVideo"]
    return vids if len(vids) >= len(ids) else None
vids = wait(sent, "telegram sendVideo", timeout=120)
for v in vids:
    f = next(iter(v["files"].values()))
    print(f"  telegram sendVideo chat={v['params']['chat_id']} file={f['filename']} {f['size']/1e6:.1f} MB caption={v['params']['caption']!r}")
print(f"[{time.time()-t0:6.1f}s] E2E OK: {len(ids)} clips recorded, stored, served and delivered")

if os.environ.get("E2E_EXTRA"):
    # second round: other options -> separate CS2 runs; requested while nothing else is queued
    extra = [("1080p", 60, "vertical", (1080, 1920), "60/1"), ("720p", 120, "horizontal", (1280, 720), "120/1")]
    h = m["highlights"][N % len(m["highlights"])]
    ids = []
    for res, fps, ori, size, rate in extra:
        r = c.post(f"/api/highlights/{h['id']}/clip", json={"resolution": res, "fps": fps, "orientation": ori})
        assert r.status_code == 201, r.text
        ids.append((r.json()["id"], size, rate))
    def done2():
        xs = [c.get(f"/api/clips/{cid}").json() for cid, _, _ in ids]
        if any(x["status"] == "failed" for x in xs):
            sys.exit(f"failed: {xs}")
        return all(x["status"] == "done" for x in xs)
    wait(done2, "extra clips")
    for cid, size, rate in ids:
        path = E2E / "hdd" / "clips" / f"clip_{cid}.mp4"
        pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
                                       capture_output=True, text=True, check=True).stdout)
        v = next(s for s in pr["streams"] if s["codec_type"] == "video")
        print(f"  clip {cid}: {v['width']}x{v['height']} {v['avg_frame_rate']}")
        assert (v["width"], v["height"]) == size and v["avg_frame_rate"] == rate
    # delete one clip: file and row are gone
    cid = ids[0][0]
    assert c.delete(f"/api/clips/{cid}").status_code == 200
    assert not (E2E / "hdd" / "clips" / f"clip_{cid}.mp4").exists() and c.get(f"/api/clips/{cid}").status_code == 404
    print(f"[{time.time()-t0:6.1f}s] E2E EXTRA OK: vertical 9:16 and 720p120 clips, delete")
