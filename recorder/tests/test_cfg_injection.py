"""H1: names from demos / API clients must never become CS2 / HLAE console commands."""

from __future__ import annotations

import pytest

from csdemo_recorder.commands import (
    GameOptions,
    build_plan,
    cfg_safe,
    cfg_value,
    check_cfg_files,
    encoder_args,
    spec_command,
)
from csdemo_recorder.models import Batch, ClipSpec

EVIL = [
    'x"\nquit\n"',
    "a\r\nmirv_streams settings add ffmpegEx pwn \"\"",
    "b;exec autoexec",
    "c\x00\x1b\\d",
    "e\nsv_cheats 1\nexec pwn",
]


def _batch(clips) -> Batch:
    return Batch(match_id=7, map="de_mirage", tickrate=64, width=1920, height=1080, fps=60, resolution="1080p",
                 demo_url="/api/internal/demos/7", demo_sha256=None, demo_size=0, clips=tuple(clips))  # fmt: skip


def _plan(batch: Batch, work_dir=r"D:\work\m7"):
    return build_plan(batch, work_dir=work_dir, ffmpeg_exe=r"C:\ffmpeg\bin\ffmpeg.exe",
                      enc=encoder_args("h264_nvenc"), opts=GameOptions())  # fmt: skip


@pytest.mark.parametrize("name", EVIL)
def test_player_and_victim_names_never_reach_cfg_lines(name):
    opts = {"pov_switches": [{"from_tick": 5300, "to_tick": 5400, "steamid": "765611980000000099", "slot": None,
                              "name": name}]}  # fmt: skip
    d = {"match_id": 7, "width": 1920, "height": 1080, "fps": 60,
         "demo": {"url": "/api/internal/demos/7"},
         "clips": [{"id": 1, "start_tick": 5000, "end_tick": 5640, "steamid": "76561198000000001",
                    "player_name": name, "spec_slot": None, "options": opts},
                   {"id": 2, "start_tick": 9000, "end_tick": 9500, "steamid": "76561198000000002",
                    "player_name": name, "spec_slot": 3, "options": opts}]}  # fmt: skip
    plan = _plan(Batch.from_api(d))
    every = "\n".join(plan.files.values())
    for bad in ("quit\n\"", "pwn", "autoexec", "\r", "\x00", "sv_cheats 1\nexec"):
        assert bad not in every
    assert "spec_player 3" in plan.files["csdemo_rec_c2_start"]
    # the clip without a slot is recorded without any spec_player, the POV switches are skipped
    assert "spec_player" not in plan.files["csdemo_rec_c1_start"]
    assert not any("pov" in k for k in plan.files)
    check_cfg_files(plan.files)


def test_spec_command_slot_only():
    c = ClipSpec(id=1, start_tick=0, end_tick=1, steamid="1", player_name="x\nquit", spec_slot=None)
    assert spec_command(c) is None
    assert spec_command(c, 5) == "spec_player 5"
    assert spec_command(c, "5;quit") is None  # type: ignore[arg-type]
    assert spec_command(c, -1) is None and spec_command(c, 100000) is None


@pytest.mark.parametrize("s", EVIL)
def test_sanitizer_strips_control_quotes_semicolons_backslashes(s):
    out = cfg_safe(s)
    assert not any(ch in out for ch in '";\\\r\n\x00\x1b')
    assert len(cfg_safe("a" * 1000)) == 240
    with pytest.raises(ValueError):
        cfg_value(s, "test")


def test_work_dir_with_newline_is_refused():
    c = ClipSpec(id=1, start_tick=5000, end_tick=5640, steamid="1", player_name="p", spec_slot=4)
    with pytest.raises(ValueError):
        _plan(_batch([c]), work_dir="D:/work\nquit")
    with pytest.raises(ValueError):
        _plan(_batch([c]), work_dir='D:/work";quit')


@pytest.mark.parametrize("line", [
    'spec_player "evil"', "spec_player 4;quit", "exec autoexec", "quit 1", "spec_player 4\r",
    'mirv_cmd addAtTick 100 "quit"', 'mirv_streams settings add ffmpegEx pwn ""', "bind k quit", "connect 1.2.3.4",
])  # fmt: skip
def test_final_guard_rejects_anything_the_builder_does_not_emit(line):
    with pytest.raises(ValueError):
        check_cfg_files({"csdemo_rec_x": f"spec_mode 1\n{line}"})


def test_final_guard_accepts_real_plans():
    c = ClipSpec(id=1, start_tick=5000, end_tick=5640, steamid="76561198000000001", player_name="p", spec_slot=4)
    check_cfg_files(_plan(_batch([c])).files)  # build_plan already ran it; must not raise
