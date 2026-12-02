"""Command building vs. what CS Demo Manager / clipforge / HLAE do (see DESIGN.md for sources)."""

from __future__ import annotations

import shlex
import subprocess

import pytest

from csdemo_recorder.commands import (
    BOOT,
    CLEAN_HUD,
    GO,
    QUIT,
    GameOptions,
    build_plan,
    cs2_cmdline,
    cs2_paths,
    encoder_args,
    ffmpeg_template_parts,
    hlae_argv,
    hlae_setting_commands,
    output_size,
    parse_markers,
    render_template,
    video_filter,
)
from csdemo_recorder.models import Batch, ClipSpec

HLAE = r"C:\HLAE\HLAE.exe"
CS2 = r"C:\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"
NVENC = encoder_args("h264_nvenc")


def batch(*clips: ClipSpec, fps=60, w=1920, h=1080) -> Batch:
    return Batch(match_id=7, map="de_mirage", tickrate=64, width=w, height=h, fps=fps, resolution=f"{h}p",
                 demo_url="/api/internal/demos/7", demo_sha256=None, demo_size=0, clips=tuple(clips))  # fmt: skip


def clip(cid, start, end, slot=4, orientation="horizontal", name="jun1or"):
    return ClipSpec(id=cid, start_tick=start, end_tick=end, steamid="7656119800000000" + str(cid), player_name=name,
                    spec_slot=slot, orientation=orientation)  # fmt: skip


# --------------------------------------------------------------------------- launch


def test_hlae_argv_matches_cs_demo_manager():
    # CSDM start-counter-strike-with-hlae.ts, CS2 branch:
    #   ['-noGui', '-autoStart', '-noConfig', '-afxDisableSteamStorage', '-customLoader',
    #    `-hookDllPath "<hlae dir>\x64\AfxHookSource2.dll"`, `-programPath "<cs2.exe>"`, `-cmdLine "..."`]
    argv = hlae_argv(HLAE, CS2, "-insecure")
    assert argv == [
        HLAE, "-noGui", "-autoStart", "-noConfig", "-afxDisableSteamStorage", "-customLoader",
        "-hookDllPath", r"C:\HLAE\x64\AfxHookSource2.dll", "-programPath", CS2, "-cmdLine", "-insecure",
    ]  # fmt: skip


def test_cs2_cmdline():
    line = cs2_cmdline(r"D:\csdemo\demos\match_7.dem", 1920, 1080)
    args = line.split()
    # CSDM: -insecure -novid +playdemo "<demo>" -width W -height H -sw (windowed)
    for a in ("-insecure", "-novid", "-sw", "-condebug", "-console", "-steam"):
        assert a in args
    assert args[args.index("-width") + 1] == "1920" and args[args.index("-height") + 1] == "1080"
    assert args[args.index("+playdemo") + 1] == '"D:/csdemo/demos/match_7.dem"'
    assert args[-2:] == ["+exec", BOOT]
    assert cs2_cmdline("x.dem", 1280, 720, extra="-fullscreen").endswith("+exec csdemo_rec_boot -fullscreen")


def test_windows_command_line_quoting():
    # What CreateProcess receives (subprocess.list2cmdline is used on Windows). CSDM builds
    # the same string by hand: -cmdLine "... +playdemo \"<demo>\" ..."
    argv = hlae_argv(HLAE, CS2, cs2_cmdline(r"D:\demos\m 7.dem", 1920, 1080))
    line = subprocess.list2cmdline(argv)
    assert r'-programPath "C:\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"' in line
    assert r'+playdemo \"D:/demos/m 7.dem\"' in line


def test_cs2_paths():
    cfg, log = cs2_paths(CS2)
    assert str(cfg) == r"C:\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg"
    assert str(log) == r"C:\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\console.log"


# --------------------------------------------------------------------------- ffmpeg


def test_encoder_args():
    assert NVENC == ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0", "-pix_fmt", "yuv420p"]
    assert encoder_args("libx264", x264_crf=20) == ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    with pytest.raises(ValueError):
        encoder_args("prores")


def test_vertical_is_center_crop_to_9_16():
    assert output_size("horizontal", 1920, 1080) == (1920, 1080)
    assert output_size("vertical", 1920, 1080) == (1080, 1920)
    assert video_filter("horizontal", 1920, 1080) == "setsar=sar=1/1"
    assert video_filter("vertical", 1920, 1080) == "setsar=sar=1/1,crop=608:1080,scale=1080:1920:flags=lanczos"
    assert output_size("vertical", 2560, 1440) == (1440, 2560)


def test_ffmpeg_ex_setting_mirrors_hlae():
    parts = ffmpeg_template_parts(r"C:\ffmpeg\bin\ffmpeg.exe", r"D:\work\c5\video.mp4", NVENC, "setsar=sar=1/1")
    rendered = render_template(parts, ffmpeg_exe="", width=1920, height=1080, fps=60)
    # HLAE's own template (shared/RecordingSettings.cpp, type ffmpeg):
    #   "{FFMPEG_PATH}" -f rawvideo -pixel_format {PIXEL_FORMAT} ... -framerate {FRAMERATE}
    #   -video_size {WIDTH}x{HEIGHT} -i pipe:0 -vf setsar=sar=1/1 <options>
    assert rendered == (
        '"C:/ffmpeg/bin/ffmpeg.exe" -hide_banner -loglevel warning -y -f rawvideo -pixel_format bgr24'
        " -framerate 60 -video_size 1920x1080 -i pipe:0 -vf setsar=sar=1/1"
        " -c:v h264_nvenc -preset p5 -tune hq -rc vbr -cq 19 -b:v 0 -pix_fmt yuv420p"
        ' "D:/work/c5/video.mp4"'
    )
    argv = shlex.split(rendered)
    assert argv[argv.index("-i") + 1] == "pipe:0"  # frames come through the pipe, never from disk
    cmds = hlae_setting_commands("csdemo_c5", parts)
    assert cmds[0] == 'mirv_streams settings add ffmpegEx csdemo_c5 ""'
    assert cmds[1].startswith('mirv_streams settings edit csdemo_c5 options "{QUOTE}C:/ffmpeg/bin/ffmpeg.exe{QUOTE}')
    assert all(c.startswith('mirv_streams settings edit csdemo_c5 options+ "') for c in cmds[2:])
    # console commands have a length limit (clipforge splits them the same way)
    assert max(len(c) for c in cmds) < 250
    with pytest.raises(ValueError):
        ffmpeg_template_parts("ffmpeg", 'D:/a"b.mp4', NVENC, "setsar=sar=1/1")


# --------------------------------------------------------------------------- cfg plan


def plan_for(*clips, **kw):
    return build_plan(batch(*clips, **kw), work_dir=r"D:\work\m7", ffmpeg_exe=r"C:\ffmpeg\bin\ffmpeg.exe", enc=NVENC,
                      opts=GameOptions())  # fmt: skip


def test_plan_sequence_matches_cs_demo_manager():
    p = plan_for(clip(1, 5000, 5640), clip(2, 9000, 9500, slot=None, name='Ke"ny'))
    f = p.files
    assert p.order == [1, 2]
    # boot (at launch) only schedules the start once the demo plays (tick >= 96, CSDM getValidTick)
    assert f[BOOT].splitlines() == ["mirv_cmd clear", f'mirv_cmd addAtTick 96 "exec {GO}"']
    go = f[GO].splitlines()
    for cmd in ["sv_cheats 1", *CLEAN_HUD, "mirv_streams record screen enabled 1", "mirv_streams record fps 60",
                "mirv_streams record startMovieWav 1", "cl_draw_only_deathnotices 1", "spec_show_xray 0",
                "tv_listen_voice_indices 0", "tv_listen_voice_indices_h 0"]:  # fmt: skip
        assert cmd in go
    # CSDM: setupTick = startTick - tickrate; go to setupTick - 1 first
    t1 = p.ticks[1]
    assert (t1.setup, t1.spec, t1.start, t1.end) == (5000 - 64, 5000 - 64 + 8, 5000, 5640)
    assert go[-1] == f"demo_gototick {5000 - 64 - 1}"
    assert f'mirv_cmd addAtTick {t1.setup} "exec csdemo_rec_c1_setup"' in go
    assert f'mirv_cmd addAtTick 5000 "exec csdemo_rec_c1_start"' in go
    assert f'mirv_cmd addAtTick 5640 "exec csdemo_rec_c1_end"' in go
    assert f'mirv_cmd addAtTick 5032 "exec csdemo_rec_p_5032"' in go and "csdemo_rec_p_5032" in f

    assert 'mirv_streams settings add ffmpegEx csdemo_c1 ""' in go and 'mirv_streams settings add ffmpegEx csdemo_c2 ""' in go
    setup = f["csdemo_rec_c1_setup"].splitlines()
    # CSDM: "spec_mode 1" must come before "spec_player <slot>"
    assert setup[-2:] == ["spec_mode 1", "spec_player 4"]
    assert f["csdemo_rec_c1_start"].splitlines() == [
        'mirv_streams record name "D:/work/m7/c1"',
        "mirv_streams record screen settings csdemo_c1",
        "mirv_streams record startMovieWav 1",
        "spec_player 4",
        "mirv_streams record start",
    ]
    end1 = f["csdemo_rec_c1_end"].splitlines()
    assert end1[0] == "mirv_streams record end" and end1[1] == "mirv_cmd clear"
    assert f'mirv_cmd addAtTick 9000 "exec csdemo_rec_c2_start"' in end1
    assert end1[-1] == f"demo_gototick {9000 - 64 - 1}"
    # unresolved slot -> no spec_player at all (never by name: console injection)
    assert not any(line.startswith("spec_player") for line in f["csdemo_rec_c2_start"].splitlines())
    assert "Ke" not in "\n".join(f.values())
    # CSDM closes the game 64 ticks after the last sequence
    end2 = f["csdemo_rec_c2_end"].splitlines()
    assert end2 == ["mirv_streams record end", "mirv_cmd clear", f'mirv_cmd addAtTick {9500 + 64} "exec {QUIT}"']
    assert f[QUIT] == "quit"
    assert p.outputs == {1: "D:/work/m7/c1/video.mp4", 2: "D:/work/m7/c2/video.mp4"}


def test_ticks_never_before_96():
    p = plan_for(clip(1, 20, 300))
    t = p.ticks[1]
    assert t.setup >= 96 and t.spec > t.setup and t.start > t.spec and t.end > t.start


def test_options():
    p = build_plan(batch(clip(1, 5000, 5100)), work_dir="w", ffmpeg_exe="ffmpeg", enc=NVENC,
                   opts=GameOptions(hud="none", player_voices=True, record_audio=False, hide_demoui=True))  # fmt: skip
    go = p.files[GO].splitlines()
    assert "cl_drawhud 0" in go and "tv_listen_voice_indices -1" in go and "demoui" in go
    assert "mirv_streams record startMovieWav 0" in go


def test_parse_markers():
    log = "foo\nexecing csdemo_rec_go\nbar execing csdemo_rec_c12_start\nexecing csdemo_rec_p_5032\nexecing other\n"
    assert parse_markers(log) == ["csdemo_rec_go", "csdemo_rec_c12_start", "csdemo_rec_p_5032"]


# --------------------------------------------------------------------------- simulation


class FakeCS2:
    """Plays a demo tick by tick and runs the cfg plan with HLAE mirv_cmd semantics.

    mirv_cmd (advancedfx shared/CommandSystem.cpp): on every tick, commands with
    last_tick < t <= tick fire; after a backwards demo_gototick nothing fires
    for the jump itself (the interval is empty).
    """

    def __init__(self, files: dict[str, str], demo_len: int = 200_000):
        self.files, self.demo_len = files, demo_len
        self.sched: list[tuple[int, str]] = []
        self.tick, self.last = 0, -1
        self.log: list[str] = []
        self.recording: int | None = None
        self.spec: str | None = None
        self.records: list[tuple[str, int, int]] = []
        self.quit = False

    def run_cmd(self, cmd: str) -> None:
        if cmd.startswith("exec "):
            name = cmd.split(maxsplit=1)[1]
            self.log.append(f"execing {name}")
            for line in self.files[name].splitlines():
                self.run_cmd(line)
        elif cmd == "mirv_cmd clear":
            self.sched = []
        elif cmd.startswith("mirv_cmd addAtTick"):
            _, _, t, rest = cmd.split(" ", 3)
            self.sched.append((int(t), rest.strip('"')))
        elif cmd.startswith("demo_gototick"):
            self.tick = int(cmd.split()[1])
        elif cmd.startswith("spec_player"):
            self.spec = cmd.split(" ", 1)[1]
        elif cmd == "mirv_streams record start":
            assert self.recording is None
            self.recording = self.tick
            self.rec_spec = self.spec
        elif cmd == "mirv_streams record end":
            self.records.append((self.rec_spec, self.recording, self.tick))
            self.recording = None
        elif cmd == "quit":
            self.quit = True

    def play(self, seek_overshoot: int = 0) -> None:
        self.run_cmd(f"exec {BOOT}")
        self.tick = 70  # demos may start a bit after tick 0 (CSDM issue #1343)
        for _ in range(1_000_000):
            if self.quit:
                return
            # CommandSystem::OnExecuteCommands: fire (last, tick], then last = tick
            due = [c for t, c in self.sched if self.last < t <= self.tick] if self.tick > self.last else []
            self.last = self.tick
            before = self.tick
            for c in due:
                self.run_cmd(c)
            if self.tick == before:
                self.tick += 1
            else:
                self.tick += seek_overshoot  # a seek may land a few ticks late
        raise AssertionError("demo never quit")


@pytest.mark.parametrize(
    "clips",
    [
        [clip(1, 5000, 5640, slot=3), clip(2, 9000, 9500, slot=7), clip(3, 30000, 31000, slot=1)],
        # out of order and overlapping highlights (same round, different players)
        [clip(4, 12000, 13000, slot=2), clip(5, 11800, 12500, slot=9), clip(6, 150, 400, slot=5)],
    ],
)
@pytest.mark.parametrize("overshoot", [0, 3])
def test_plan_records_every_clip_once_in_one_run(clips, overshoot):
    p = plan_for(*clips)
    game = FakeCS2(p.files)
    game.play(seek_overshoot=overshoot)
    expected = sorted(clips, key=lambda c: c.start_tick)
    assert [(f"{c.spec_slot}", p.ticks[c.id].start, p.ticks[c.id].end) for c in expected] == game.records
    starts = [m for m in parse_markers("\n".join(game.log)) if m.endswith("_start")]
    assert starts == [f"csdemo_rec_c{c.id}_start" for c in expected]
    assert game.quit
