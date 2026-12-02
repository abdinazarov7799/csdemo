"""Phase 5 effects: HLAE command sequences per effect, slow motion, 9:16 reframing (sources: DESIGN.md "Effects")."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from csdemo_recorder.commands import GO, GameOptions, build_plan, encoder_args, parse_markers
from csdemo_recorder.effects import (
    ClipEffects,
    PovSwitch,
    atempo,
    deathmsg_commands,
    output_duration,
    post_plan,
    rec_fps,
    setup_commands,
    speed_segments,
    voice_commands,
    voice_mask,
)
from csdemo_recorder.media import finalize_post, probe
from csdemo_recorder.models import Batch, ClipSpec
from csdemo_recorder.runner import Recorder
from tests.test_commands import FakeCS2
from tests.test_runtime import StubApi, batch_json, demo_bytes, settings

NVENC = encoder_args("h264_nvenc")
SID = "76561198000000042"
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")


def fx(**kw) -> ClipEffects:
    return ClipEffects.from_api(kw)


def spec(cid=1, start=5000, end=5640, slot=4, e: ClipEffects | None = None, orientation="horizontal") -> ClipSpec:
    return ClipSpec(id=cid, start_tick=start, end_tick=end, steamid=SID, player_name="jun1or", spec_slot=slot,
                    orientation=orientation, effects=e)  # fmt: skip


def plan(*clips, fps=60):
    b = Batch(match_id=7, map="de_mirage", tickrate=64, width=1920, height=1080, fps=fps, resolution="1080p",
              demo_url="/x", demo_sha256=None, demo_size=0, clips=tuple(clips))  # fmt: skip
    return build_plan(b, work_dir="D:/w", ffmpeg_exe="ffmpeg", enc=NVENC, opts=GameOptions())


# --------------------------------------------------------------------------- parsing


def test_from_api_defaults_and_sanitising():
    assert ClipEffects.from_api(None) is None
    e = ClipEffects.from_api({})
    assert (e.hud, e.xray, e.highlight_kills, e.voice, e.slowmo, e.speed, e.framing) == (None, False, True, None, "off", 1.0, "crop")
    e = fx(hud="bogus", speed=0.3, slowmo="weird", framing="zoom", future_option=1)
    assert e.hud is None and e.speed == 0.25 and e.slowmo == "off" and e.framing == "crop"
    e = fx(pov_switches=[{"from_tick": 900, "to_tick": 950, "steamid": "9", "slot": 3}, {"from_tick": 100, "to_tick": 120, "steamid": "8"}])
    assert [p.from_tick for p in e.pov_switches] == [100, 900]


# --------------------------------------------------------------------------- console commands per effect


def test_hud_modes():
    for hud, cmds in {
        "full": ["cl_drawhud 1", "cl_draw_only_deathnotices 0"],
        "deathnotices": ["cl_drawhud 1", "cl_draw_only_deathnotices 1"],
        "none": ["cl_drawhud 0"],
    }.items():
        out = setup_commands(fx(hud=hud), SID, default_hud="full", default_voice=False)
        assert out[: len(cmds)] == cmds
    # no per-clip HUD -> the recorder's RECORDER_HUD
    assert setup_commands(fx(), SID, default_hud="none", default_voice=False)[0] == "cl_drawhud 0"


def test_xray():
    assert "spec_show_xray 1" in setup_commands(fx(xray=True), SID, default_hud="full", default_voice=False)
    assert "spec_show_xray 0" in setup_commands(fx(xray=False), SID, default_hud="full", default_voice=False)


def test_voice_matches_cs_demo_manager():
    # CSDM json-actions-file-generator.ts enablePlayerVoices / disablePlayerVoices
    assert voice_commands(True) == ["voice_enable 1", "tv_listen_voice_indices -1", "tv_listen_voice_indices_h -1"]
    assert voice_commands(False) == ["voice_enable 0", "tv_listen_voice_indices 0", "tv_listen_voice_indices_h 0"]
    on = setup_commands(fx(voice=True), SID, default_hud="full", default_voice=False)
    off = setup_commands(fx(voice=False), SID, default_hud="full", default_voice=True)
    dflt = setup_commands(fx(), SID, default_hud="full", default_voice=True)
    assert "tv_listen_voice_indices -1" in on and "tv_listen_voice_indices 0" in off and "voice_enable 1" in dflt
    # CSDM generatePlayerVoicesValues: bit per user id, low/high 32-bit words
    assert voice_mask([1, 3, 7]) == (0b10001010, 0)
    assert voice_mask([33]) == (0, 2)
    assert voice_mask([31]) == (-(1 << 31), 0)  # signed convar


def test_killfeed_highlight_uses_mirv_deathmsg_local_player():
    # HLAE DeathMsg.cpp: "mirv_deathmsg localPlayer default|<userid>|<xuid>..." with XUID as x<steamid64>
    assert deathmsg_commands(SID, True) == ["mirv_deathmsg clear", f"mirv_deathmsg localPlayer x{SID}"]
    assert deathmsg_commands(SID, False) == ["mirv_deathmsg clear", "mirv_deathmsg localPlayer default"]
    assert deathmsg_commands("bad;id", True)[-1] == "mirv_deathmsg localPlayer default"


def test_plan_without_effects_is_unchanged():
    p = plan(spec())
    assert "mirv_deathmsg" not in "\n".join(p.files.values())
    assert "record fps" not in p.files["csdemo_rec_c1_start"]


def test_plan_applies_effects_in_setup_and_start():
    e = fx(hud="none", xray=True, voice=True, highlight_kills=True)
    p = plan(spec(e=e))
    setup = p.files["csdemo_rec_c1_setup"].splitlines()
    assert setup == [*setup_commands(e, SID, default_hud="deathnotices", default_voice=False), "spec_mode 1", "spec_player 4"]
    start = p.files["csdemo_rec_c1_start"].splitlines()
    # the start stage stays self-sufficient: effects again, then camera, then record start
    assert start[:4] == ['mirv_streams record name "D:/w/c1"', "mirv_streams record screen settings csdemo_c1",
                         "mirv_streams record startMovieWav 1", "mirv_streams record fps 60"]  # fmt: skip
    for cmd in ("cl_drawhud 0", "spec_show_xray 1", "tv_listen_voice_indices -1", f"mirv_deathmsg localPlayer x{SID}"):
        assert cmd in start
    assert start[-2:] == ["spec_player 4", "mirv_streams record start"]
    # with effects the HLAE pipe records the full 16:9 frame (reframed later), even for 9:16
    p = plan(spec(e=e, orientation="vertical"))
    assert "crop=" not in p.files[GO]


@pytest.mark.parametrize("speed,fps,expected", [(0.5, 60, 120), (0.25, 60, 240), (0.5, 120, 240), (0.25, 120, 480)])
def test_slowmo_records_more_frames_per_game_second(speed, fps, expected):
    e = fx(slowmo="all", speed=speed)
    assert rec_fps(fps, e) == expected
    assert rec_fps(fps, fx(slowmo="off", speed=speed)) == fps
    assert rec_fps(fps, fx(slowmo="kill", speed=speed)) == fps  # no kill ticks -> nothing to slow down
    p = plan(spec(e=e), spec(cid=2, start=9000, end=9100, e=fx()), fps=fps)
    assert f"mirv_streams record fps {expected}" in p.files["csdemo_rec_c1_start"].splitlines()
    # the next clip records at normal speed again
    assert f"mirv_streams record fps {fps}" in p.files["csdemo_rec_c1_end"].splitlines()
    assert f"mirv_streams record fps {fps}" in p.files["csdemo_rec_c2_start"].splitlines()


class TrackingCS2(FakeCS2):
    """FakeCS2 that also logs camera changes while recording."""

    def __init__(self, files):
        super().__init__(files)
        self.cams: list[tuple[int, str]] = []

    def run_cmd(self, cmd):
        super().run_cmd(cmd)
        if cmd.startswith("spec_player") and self.recording is not None:
            self.cams.append((self.tick, cmd.split(" ", 1)[1]))


def test_victim_pov_switch_is_scheduled_inside_the_clip():
    e = fx(pov_switches=[{"from_tick": 5300, "to_tick": 5420, "steamid": "9", "slot": 8, "name": "victim"},
                         {"from_tick": 9999, "to_tick": 10050, "steamid": "9", "slot": 8}])  # fmt: skip
    p = plan(spec(e=e))
    assert p.files["csdemo_rec_c1_pov0"].splitlines() == ["spec_mode 1", "spec_player 8"]
    assert p.files["csdemo_rec_c1_pov0b"].splitlines() == ["spec_mode 1", "spec_player 4"]
    assert "csdemo_rec_c1_pov1" not in p.files  # outside the clip
    go = p.files[GO]
    assert 'mirv_cmd addAtTick 5300 "exec csdemo_rec_c1_pov0"' in go and 'mirv_cmd addAtTick 5420 "exec csdemo_rec_c1_pov0b"' in go
    game = TrackingCS2(p.files)
    game.play()
    assert game.records == [("4", 5000, 5640)]
    assert (5300, "8") in game.cams and (5420, "4") in game.cams
    assert [m for m in parse_markers("\n".join(game.log)) if "pov" in m] == ["csdemo_rec_c1_pov0", "csdemo_rec_c1_pov0b"]


def test_pov_switch_without_slot_is_skipped_never_by_name():
    p = plan(spec(e=ClipEffects(pov_switches=(PovSwitch(5300, 5400, "9", None, 'Vi"ct;im'),))))
    assert "csdemo_rec_c1_pov0" not in p.files
    assert "Vi" not in "\n".join(p.files.values()) and "exec csdemo_rec_c1_pov0" not in p.files[GO]


# --------------------------------------------------------------------------- slow-motion timing


def test_speed_segments():
    assert speed_segments(None, 0, 640, 64) == [(0.0, None, 1.0)]
    assert speed_segments(fx(slowmo="all", speed=0.5), 0, 640, 64) == [(0.0, None, 0.5)]
    # two kills 0.6 s apart -> one merged window; a third alone
    segs = speed_segments(fx(slowmo="kill", speed=0.5, kill_ticks=[320, 358, 576]), 0, 640, 64)
    assert segs == [(0.0, 4.5, 1.0), (4.5, 6.09375, 0.5), (6.09375, 8.5, 1.0), (8.5, 9.5, 0.5), (9.5, None, 1.0)]
    assert output_duration(segs, 10.0) == pytest.approx(4.5 + 1.59375 * 2 + 2.40625 + 1.0 * 2 + 0.5)
    # a window that reaches the end of the take runs to the end
    assert speed_segments(fx(slowmo="kill", speed=0.5, kill_ticks=[620]), 0, 640, 64)[-1] == (9.1875, None, 0.5)
    assert atempo(0.5) == "atempo=0.5" and atempo(0.25) == "atempo=0.5,atempo=0.5"


# --------------------------------------------------------------------------- post-processing (real ffmpeg)


def _take(tmp: Path, w: int, h: int, fps: int, seconds: float) -> tuple[Path, Path]:
    v, a = tmp / "video.mp4", tmp / "audio.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={fps}", "-t", str(seconds),
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(v)], check=True)  # fmt: skip
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}", str(a)], check=True)
    return v, a


def _run_post(tmp_path, e, *, orientation="horizontal", fps=30, seconds=2.0, w=640, h=360, out=None):
    rfps = rec_fps(fps, e)
    v, a = _take(tmp_path, w, h, rfps, seconds)
    ow, oh = out or ((h, h * 16 // 9) if orientation == "vertical" else (w, h))
    pp = post_plan(e, orientation=orientation, in_w=w, in_h=h, out_w=ow, out_h=oh, fps=fps, start_tick=1000,
                   end_tick=1000 + int(seconds * 64), tickrate=64, has_audio=True)  # fmt: skip
    assert pp.graph
    dest = finalize_post("ffmpeg", v, a, tmp_path / "out.mp4", pp.graph, encoder_args("libx264", x264_preset="ultrafast"))
    info = probe("ffprobe", dest)
    return info, output_duration(pp.segments, seconds)


@needs_ffmpeg
def test_post_slowmo_all_doubles_duration(tmp_path):
    info, expected = _run_post(tmp_path, fx(slowmo="all", speed=0.5), seconds=2.0)
    assert expected == pytest.approx(4.0)
    assert abs(info["duration_s"] - 4.0) < 0.15 and info["fps"] == "30/1" and info["has_audio"]


@needs_ffmpeg
def test_post_slowmo_around_kill(tmp_path):
    # kill at 1 s: [0.5, 1.5] plays at 0.25x -> 0.5 + 4 + 0.5 = 5 s
    info, expected = _run_post(tmp_path, fx(slowmo="kill", speed=0.25, kill_ticks=[1064]), seconds=2.0)
    assert expected == pytest.approx(5.0)
    assert abs(info["duration_s"] - 5.0) < 0.15 and info["has_audio"]


@needs_ffmpeg
@pytest.mark.parametrize("framing", ["crop", "blur"])
def test_post_vertical(tmp_path, framing):
    info, expected = _run_post(tmp_path, fx(framing=framing), orientation="vertical", seconds=1.0)
    assert (info["width"], info["height"]) == (360, 640)
    assert abs(info["duration_s"] - 1.0) < 0.15 and info["has_audio"]


def test_horizontal_without_slowmo_needs_no_reencode():
    pp = post_plan(fx(xray=True), orientation="horizontal", in_w=1920, in_h=1080, out_w=1920, out_h=1080, fps=60,
                   start_tick=0, end_tick=640, tickrate=64, has_audio=True)  # fmt: skip
    assert pp.graph is None
    pp = post_plan(fx(), orientation="vertical", in_w=1920, in_h=1080, out_w=1080, out_h=1920, fps=60,
                   start_tick=0, end_tick=640, tickrate=64, has_audio=False)  # fmt: skip
    # centre crop on the crosshair + kill-feed corner overlay
    assert "crop=608:1080:656:0" in pp.graph and "crop=690:324:1230:0" in pp.graph and "[a]" not in pp.graph


# --------------------------------------------------------------------------- fake backend end to end


@needs_ffmpeg
def test_fake_pipeline_with_effects(tmp_path):
    cfg = settings(tmp_path, fake_max_seconds=None)
    clips = [
        {"id": 21, "start_tick": 6400, "end_tick": 6528, "steamid": SID, "player_name": "jun1or", "spec_slot": 2,
         "orientation": "vertical", "round": 4, "kind": "segment",
         "options": {"slowmo": "all", "speed": 0.5, "xray": True, "framing": "blur"}},
        {"id": 22, "start_tick": 7000, "end_tick": 7064, "steamid": SID, "player_name": "jun1or", "spec_slot": 2,
         "orientation": "vertical", "round": 5, "kind": "segment",
         "options": {"pov_switches": [{"from_tick": 7010, "to_tick": 7040, "steamid": "9", "slot": 5, "name": "v"}]}},
    ]  # fmt: skip
    api = StubApi(batch_json(fps=30, w=640, h=360, clips=clips), demo_bytes())
    rec = Recorder(cfg, api=api)
    assert rec.preflight(force=True) == []
    assert rec.handle(21) == "match 3: 2/2 clips done"
    durs = {}
    for cid in (21, 22):
        data, meta = api.uploads[cid]
        out = tmp_path / f"{cid}.mp4"
        out.write_bytes(data)
        info = probe("ffprobe", out)
        assert (info["width"], info["height"]) == (360, 640) and info["has_audio"] and info["fps"] == "30/1"
        durs[cid] = info["duration_s"]
    assert abs(durs[21] - 4.0) < 0.2  # 2 game seconds at half speed
    assert abs(durs[22] - 1.0) < 0.2
    # the plan written for inspection has the per-clip commands
    plan_dir = next((tmp_path / "work").glob("match_*/plan"), None)
    assert plan_dir is None  # work dir removed after the batch
    assert json.dumps(api.statuses).count('"failed"') == 0
