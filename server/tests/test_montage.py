"""Phase 5: music uploads, kill search, render jobs (montage / narezka / round), composition (SQLite, no Redis)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from csdemo.montage.compose import build_compose, probe
from tests.test_clips import AUTH, app_env, client, upload  # noqa: F401  (fixtures)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def audio_file(tmp: Path, name: str, codec_args: list[str], seconds=3) -> Path:
    p = tmp / name
    ff("-f", "lavfi", "-i", f"sine=frequency=660:sample_rate=44100:duration={seconds}", *codec_args, str(p))
    return p


def av_mp4(path: Path, seconds: float, size="320x180", freq=440) -> Path:
    ff("-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30", "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000",
       "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
       "-movflags", "+faststart", str(path))  # fmt: skip
    return path


def upload_music(client, path: Path, name: str | None = None):
    return client.post("/api/montage/music", files={"file": (name or path.name, path.read_bytes())})


# --------------------------------------------------------------------------- music


def test_music_upload_validated_by_ffprobe(client, tmp_path):
    ok = {
        "a.mp3": ["-c:a", "libmp3lame"],
        "a.m4a": ["-c:a", "aac"],
        "a.ogg": ["-c:a", "libvorbis"],
        "a.wav": [],
    }
    ids = []
    for name, codec in ok.items():
        r = upload_music(client, audio_file(tmp_path, name, codec))
        assert r.status_code == 201, (name, r.text)
        t = r.json()
        assert abs(t["duration_s"] - 3) < 0.2 and t["name"] == "a"
        ids.append(t["id"])
    # the extension does not matter, the content does: an MP3 called .wav is accepted as mp3
    r = upload_music(client, tmp_path / "a.mp3", name="song.wav")
    assert r.status_code == 201 and r.json()["format"] == "mp3"
    # text renamed to .mp3, a video renamed to .m4a, a too-short track
    (tmp_path / "fake.mp3").write_text("not audio at all " * 100)
    assert upload_music(client, tmp_path / "fake.mp3").status_code == 400
    video = av_mp4(tmp_path / "v.mp4", 2)
    r = upload_music(client, video, name="v.m4a")
    assert r.status_code == 400 and "video" in r.json()["detail"]
    short = audio_file(tmp_path, "short.mp3", ["-c:a", "libmp3lame"], seconds=0.4)
    assert upload_music(client, short).status_code == 400

    lst = client.get("/api/montage/music").json()
    assert len(lst) == 5
    f = client.get(lst[0]["url"])
    assert f.status_code == 200 and f.headers["content-type"].startswith("audio/")
    assert client.delete(f"/api/montage/music/{ids[0]}").json() == {"ok": True}
    assert len(client.get("/api/montage/music").json()) == 4


def test_music_size_limit(app_env, monkeypatch, tmp_path):
    monkeypatch.setenv("CSDEMO_MUSIC_MAX_MB", "1")
    from fastapi.testclient import TestClient

    from csdemo.api import config, main

    config.get_settings.cache_clear()
    with TestClient(main.create_app()) as c:
        big = audio_file(tmp_path, "big.wav", [], seconds=20)  # ~1.7 MB of PCM
        assert big.stat().st_size > 1024 * 1024
        assert upload_music(c, big).status_code == 413
        assert list((app_env / "data" / "music").rglob("*.wav")) == []  # nothing left behind


# --------------------------------------------------------------------------- kills


def test_kill_search(client):
    mid = upload(client)
    r = client.get("/api/montage/kills", params={"steamid": "a1"}).json()
    assert r["total"] == 5 and all(k["attacker_steamid"] == "a1" and k["match_id"] == mid for k in r["kills"])
    assert r["kills"][0]["demo_available"] is True and r["weapons"] == ["ak47"] and r["maps"] == ["de_test"]
    assert client.get("/api/montage/kills", params={"steamid": "a1", "headshot": True}).json()["total"] == 0
    assert client.get("/api/montage/kills", params={"steamid": "a1", "weapon": "awp"}).json()["total"] == 0
    assert client.get("/api/montage/kills", params={"steamid": "a1", "map": "de_test", "round": 1}).json()["total"] == 5
    assert client.get("/api/montage/kills").status_code == 400


# --------------------------------------------------------------------------- jobs


def test_job_ignores_client_kill_metadata_and_rejects_foreign_kills(client):
    """H1 (server side): victim names/steamids reach the recorder's console, so they come from the DB only."""
    mid = upload(client)
    k = client.get("/api/montage/kills", params={"steamid": "a1", "match_id": mid}).json()["kills"][0]
    evil = {"tick": k["tick"], "victim_steamid": "76561198000000666", "victim_name": 'x"\nquit\n'}
    seg = {"match_id": mid, "steamid": "a1", "start_tick": k["tick"] - 192, "end_tick": k["tick"] + 64,
           "kills": [evil], "effects": {"enemy_pov": "switch"}}  # fmt: skip
    job = client.post("/api/montage/jobs", json={"segments": [seg]}).json()
    b = claim(client, job["segments"][0]["clip_id"])
    o = next(c for c in b["clips"] if c["id"] == job["segments"][0]["clip_id"])["options"]
    assert [sw["steamid"] for sw in o["pov_switches"]] == [k["victim_steamid"]]
    assert "quit" not in str(b) and "76561198000000666" not in str(b)

    # replay label comes from the DB name too
    seg2 = {**seg, "kills": [{"kill_id": k["id"], "victim_name": "evil"}], "effects": {"enemy_pov": "replay"}}
    job = client.post("/api/montage/jobs", json={"segments": [seg2]}).json()
    assert job["segments"][1]["steamid"] == k["victim_steamid"] and "evil" not in job["segments"][1]["label"]

    # a kill id of another match, a tick without a kill, a kill without id/tick: rejected
    mid2 = upload(client, b"y" * 100, name="other.dem")
    k2 = client.get("/api/montage/kills", params={"steamid": "a1", "match_id": mid2}).json()["kills"][0]
    for bad in ({"kill_id": k2["id"]}, {"tick": k["tick"] + 1}, {"victim_name": "x"}, {"kill_id": 10**9}):
        r = client.post("/api/montage/jobs", json={"segments": [{**seg, "kills": [bad]}]})
        assert r.status_code == 400, (bad, r.text)


def kill_segments(client, mid, steamid="a1", pre=3.0, post=1.0, effects=None, n=5):
    kills = client.get("/api/montage/kills", params={"steamid": steamid, "match_id": mid}).json()["kills"][:n]
    return [
        {"match_id": mid, "steamid": steamid, "start_tick": k["tick"] - int(pre * 64), "end_tick": k["tick"] + int(post * 64),
         "kills": [{"tick": k["tick"], "victim_steamid": k["victim_steamid"], "victim_name": k["victim_name"]}],
         "effects": effects or {}}
        for k in kills
    ]  # fmt: skip


def claim(client, clip_id):
    return client.post("/api/internal/recorder/claim", json={"clip_id": clip_id, "recorder_id": "r1"}, headers=AUTH).json()["batch"]


def test_job_merges_overlapping_kills_and_expands_effects(client):
    mid = upload(client)
    segs = kill_segments(client, mid)  # five kills 50 ticks apart -> overlapping windows
    job = client.post("/api/montage/jobs", json={"kind": "narezka", "segments": segs}).json()
    assert job["segments_total"] == 1 and job["status"] == "recording" and job["title"] == "Narezka: a1"
    seg = job["segments"][0]
    assert (seg["start_tick"], seg["end_tick"]) == (segs[0]["start_tick"], segs[-1]["end_tick"])

    job = client.post("/api/montage/jobs", json={"merge_overlaps": False, "segments": segs}).json()
    assert job["segments_total"] == 5

    # victim POV: "switch" inside the segment, "replay" as an extra segment from the victim's eyes
    eff = {"enemy_pov": "switch", "slowmo": "kill", "speed": 0.25, "xray": True, "hud": "none"}
    job = client.post("/api/montage/jobs", json={"merge_overlaps": False, "orientation": "vertical", "framing": "blur",
                                                 "segments": kill_segments(client, mid, effects=eff, n=1)}).json()  # fmt: skip
    b = claim(client, job["segments"][0]["clip_id"])
    o = next(c for c in b["clips"] if c["id"] == job["segments"][0]["clip_id"])["options"]
    k = segs[0]["kills"][0]
    assert o["slowmo"] == "kill" and o["speed"] == 0.25 and o["kill_ticks"] == [k["tick"]] and o["xray"] and o["hud"] == "none"
    assert o["framing"] == "blur" and o["highlight_kills"] is True
    assert o["pov_switches"] == [{"from_tick": k["tick"] - 128, "to_tick": k["tick"] + 19, "steamid": "b1", "slot": 3}]

    job = client.post("/api/montage/jobs", json={"merge_overlaps": False,
                                                 "segments": kill_segments(client, mid, effects={"enemy_pov": "replay"}, n=2)}).json()  # fmt: skip
    assert [s["steamid"] for s in job["segments"]] == ["a1", "b1", "a1", "b2"]
    assert job["segments"][1]["label"] == "replay: b1"

    bad = kill_segments(client, mid, n=1)
    bad[0]["steamid"] = "zz"
    assert client.post("/api/montage/jobs", json={"segments": bad}).status_code == 400
    bad = kill_segments(client, mid, n=1)
    bad[0]["effects"] = {"speed": 0.3}
    assert client.post("/api/montage/jobs", json={"segments": bad}).status_code == 422
    assert client.post("/api/montage/jobs", json={"segments": [{**kill_segments(client, mid, n=1)[0], "match_id": 999}]}).status_code == 404
    # segments are internal: not in the gallery
    assert client.get("/api/clips").json() == []


def finish_segments(client, job, tmp_path, durations, fail=()):
    """Act as the recorder: claim and upload an MP4 for every segment clip."""
    ids = [s["clip_id"] for s in job["segments"]]
    for cid in ids:
        claim(client, cid)  # no-op for clips claimed already
    for i, cid in enumerate(ids):
        if i in fail:
            client.post(f"/api/internal/clips/{cid}/status", json={"status": "failed", "error": "boom"}, headers=AUTH)
            continue
        mp4 = av_mp4(tmp_path / f"seg{cid}.mp4", durations[i], freq=300 + 100 * i)
        r = client.put(f"/api/internal/clips/{cid}/file?duration_s={durations[i]}", content=mp4.read_bytes(), headers=AUTH)
        assert r.status_code == 200, r.text


def test_montage_composed_with_music_when_segments_are_done(client, tmp_path):
    mid = upload(client)
    music = upload_music(client, audio_file(tmp_path, "m.ogg", ["-c:a", "libvorbis"], seconds=4)).json()
    segs = kill_segments(client, mid, n=1) + kill_segments(client, mid, steamid="a2", n=2)
    body = {"kind": "montage", "title": "Test montaj", "resolution": "720p", "orientation": "vertical",
            "transition": "crossfade", "transition_s": 0.5, "merge_overlaps": False, "game_volume": 0.5,
            "music": {"music_id": music["id"], "offset_s": 0.5, "volume": 0.9, "fade_in_s": 0.5, "fade_out_s": 1}, "segments": segs}  # fmt: skip
    job = client.post("/api/montage/jobs", json=body).json()
    assert job["segments_total"] == 3
    durs = [2.0, 1.5, 2.5]
    finish_segments(client, job, tmp_path, durs)
    job = client.get(f"/api/montage/jobs/{job['id']}").json()
    assert job["status"] == "done", job
    out = job["output_clip"]
    assert out["kind"] == "montage" and out["detail"] == "Test montaj" and out["status"] == "done"
    assert (out["width"], out["height"]) == (720, 1280)
    assert abs(out["duration_s"] - (sum(durs) - 2 * 0.5)) < 0.15
    path = client.data_dir / "clips" / Path(out["file_url"]).parent.name
    f = client.get(out["file_url"])
    assert f.status_code == 200
    (tmp_path / "out.mp4").write_bytes(f.content)
    info = probe("ffprobe", tmp_path / "out.mp4")
    assert info["has_audio"] and info["fps"] == "60/1"
    # music is mixed in: the output has content where the music plays (vs. the 440 Hz game tone only)
    assert spectral_peak(tmp_path / "out.mp4", 0.2) != spectral_peak(tmp_path / f"seg{job['segments'][0]['clip_id']}.mp4", 0.2)
    # only the result is in the gallery
    assert [c["id"] for c in client.get("/api/clips").json()] == [out["id"]]
    assert job["progress"] == 1.0 and job["segments_done"] == 3
    del path

    # recompose without music and with hard cuts: no new recording
    r = client.post(f"/api/montage/jobs/{job['id']}/recompose", json={"remove_music": True, "transition": "none"})
    assert r.status_code == 200, r.text
    j2 = r.json()
    assert j2["status"] == "done" and j2["output_clip"]["id"] != out["id"]
    assert abs(j2["output_clip"]["duration_s"] - sum(durs)) < 0.15

    # share -> friends feed
    client.patch(f"/api/montage/jobs/{job['id']}", json={"shared": True})
    feed = client.get("/api/montage/feed").json()
    assert [x["job_id"] for x in feed] == [job["id"]] and feed[0]["clip"]["id"] == j2["output_clip"]["id"]

    assert client.delete(f"/api/montage/jobs/{job['id']}").json() == {"ok": True}
    assert client.get(f"/api/montage/jobs/{job['id']}").status_code == 404
    assert len(client.get("/api/clips").json()) == 2  # results stay


def spectral_peak(path: Path, at: float) -> int:
    """Dominant frequency (Hz, coarse) around ``at`` seconds."""
    import numpy as np

    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-t", "0.5", "-i", str(path), "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout  # fmt: skip
    a = np.frombuffer(raw, dtype=np.int16).astype(float)
    spec = np.abs(np.fft.rfft(a))
    return int(np.argmax(spec) * 8000 / len(a)) // 20


def test_failed_segments_are_skipped_or_fail_the_job(client, tmp_path):
    mid = upload(client)
    job = client.post("/api/montage/jobs", json={"merge_overlaps": False, "transition": "none", "resolution": "720p",
                                                 "segments": kill_segments(client, mid, n=3)}).json()  # fmt: skip
    finish_segments(client, job, tmp_path, [1.0, 1.0, 1.0], fail={1})
    job = client.get(f"/api/montage/jobs/{job['id']}").json()
    assert job["status"] == "done" and job["note"] == "1 segment(s) failed and were skipped"
    assert abs(job["output_clip"]["duration_s"] - 2.0) < 0.15 and job["segments_failed"] == 1

    job = client.post("/api/montage/jobs", json={"merge_overlaps": False, "segments": kill_segments(client, mid, n=2)}).json()
    finish_segments(client, job, tmp_path, [1.0, 1.0], fail={0, 1})
    job = client.get(f"/api/montage/jobs/{job['id']}").json()
    assert job["status"] == "failed" and "no segment was recorded" in job["error"]


def test_full_round_job(client, tmp_path):
    mid = upload(client)
    m = client.get(f"/api/matches/{mid}").json()
    r1 = m["rounds"][0]
    job = client.post("/api/montage/jobs/round", json={"match_id": mid, "round": 1, "steamid": "a1", "resolution": "720p",
                                                       "effects": {"slowmo": "kill", "speed": 0.5}}).json()  # fmt: skip
    assert job["kind"] == "round" and job["segments_total"] == 1 and job["options"]["transition"] == "none"
    seg = job["segments"][0]
    # synthetic round: start 10000, freeze end 11000, end 18000; next round starts at 20000
    assert (seg["start_tick"], seg["end_tick"]) == (11000 - 128, r1["end_tick"] + 192)
    b = claim(client, seg["clip_id"])
    assert len(b["clips"][0]["options"]["kill_ticks"]) == 5
    finish_segments(client, job, tmp_path, [1.5])
    job = client.get(f"/api/montage/jobs/{job['id']}").json()
    assert job["status"] == "done" and job["output_clip"]["kind"] == "round"
    assert client.post("/api/montage/jobs/round", json={"match_id": mid, "round": 9, "steamid": "a1"}).status_code == 404


def test_highlight_clip_effects_and_framing(client):
    mid = upload(client)
    hl = client.get(f"/api/matches/{mid}").json()["highlights"]
    a = client.post(f"/api/highlights/{hl[0]['id']}/clip", json={"orientation": "vertical"}).json()
    # same request -> same clip; other framing or effects -> another recording
    assert client.post(f"/api/highlights/{hl[0]['id']}/clip", json={"orientation": "vertical"}).json()["id"] == a["id"]
    b = client.post(f"/api/highlights/{hl[0]['id']}/clip", json={"orientation": "vertical", "framing": "blur"}).json()
    c = client.post(f"/api/highlights/{hl[0]['id']}/clip",
                    json={"orientation": "vertical", "effects": {"slowmo": "kill", "speed": 0.5, "enemy_pov": "switch"}}).json()  # fmt: skip
    assert len({a["id"], b["id"], c["id"]}) == 3
    assert client.post(f"/api/highlights/{hl[0]['id']}/clip", json={"effects": {"enemy_pov": "replay"}}).status_code == 400
    batch = claim(client, a["id"])
    opts = {x["id"]: x["options"] for x in batch["clips"]}
    assert opts[a["id"]]["framing"] == "crop" and opts[b["id"]]["framing"] == "blur"
    assert len(opts[c["id"]]["kill_ticks"]) == 5 and len(opts[c["id"]]["pov_switches"]) == 5
    assert all(sw["slot"] == 3 for sw in opts[c["id"]]["pov_switches"])


# --------------------------------------------------------------------------- compose (pure)


def test_build_compose_crossfade_offsets_and_music():
    plan = build_compose([(Path("a.mp4"), 4.0, True), (Path("b.mp4"), 3.0, False), (Path("c.mp4"), 5.0, True)],
                         Path("o.mp4"), width=1080, height=1920, fps=60, transition_s=0.5,
                         music=__import__("csdemo.montage.compose", fromlist=["MusicMix"]).MusicMix(Path("m.mp3"), offset_s=12))  # fmt: skip
    g = plan.args[plan.args.index("-filter_complex") + 1]
    assert plan.duration_s == pytest.approx(11.0)
    assert "xfade=transition=fade:duration=0.5:offset=3.5" in g and "xfade=transition=fade:duration=0.5:offset=6" in g
    assert "anullsrc=r=48000:cl=stereo" in g  # segment without audio gets silence
    assert "atrim=end=11,asetpts=PTS-STARTPTS,volume=0.8,afade=t=in:st=0:d=1,afade=t=out:st=9:d=2" in g
    i = plan.args.index("m.mp3")
    assert plan.args[i - 5: i - 1] == ["-stream_loop", "-1", "-ss", "12"]
    # crossfade never longer than ~half of the shortest segment
    p2 = build_compose([(Path("a.mp4"), 0.6, True), (Path("b.mp4"), 3.0, True)], Path("o.mp4"), width=1280, height=720, fps=60,
                       transition_s=2.0)  # fmt: skip
    assert p2.transition_s == pytest.approx(0.27) and p2.duration_s == pytest.approx(3.33)
    p3 = build_compose([(Path("a.mp4"), 2, True), (Path("b.mp4"), 3, True)], Path("o.mp4"), width=1280, height=720, fps=60,
                       transition="none")  # fmt: skip
    assert "concat=n=2:v=1:a=1" in p3.args[p3.args.index("-filter_complex") + 1] and p3.duration_s == 5
    json.dumps(plan.args)
