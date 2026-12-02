"""Pure command building for the HLAE/CS2 backend (unit-tested, no I/O).

How it works (details and sources in recorder/DESIGN.md):

* HLAE starts CS2 with its hook (-customLoader -hookDllPath x64/AfxHookSource2.dll),
  exactly like CS Demo Manager's start-counter-strike-with-hlae.ts, with
  ``-insecure`` and ``+playdemo``. ``-condebug`` makes CS2 write console.log, which
  the recorder tails for progress markers (as clipforge does).
* Ticks are driven by HLAE's own command scheduler ``mirv_cmd addAtTick`` (CS Demo
  Manager uses its own CS2 server plugin for this, clipforge uses mirv_cmd). Every
  stage is a small cfg file; ``exec <name>`` prints "execing <name>" into
  console.log, so cfg names double as progress markers.
* Each clip is recorded with ``mirv_streams record start/end``; HLAE pipes the raw
  frames into FFmpeg (an ``ffmpegEx`` recording setting with our own command line,
  NVENC or libx264) which writes the MP4 directly - no TGA/raw frames on disk.
* Between clips: ``mirv_cmd clear`` + schedule the next clip + ``demo_gototick``
  (the demo is loaded once per batch). After the last clip the game quits.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from .effects import hud_commands, rec_fps, setup_commands
from .models import Batch, ClipSpec

log = logging.getLogger("csdemo_recorder.commands")

PREFIX = "csdemo_rec_"
BOOT = f"{PREFIX}boot"
GO = f"{PREFIX}go"
QUIT = f"{PREFIX}quit"
MARKER_RE = re.compile(r"execing\s+(csdemo_rec_[A-Za-z0-9_]+)")
# CS Demo Manager (json-actions-file-generator.ts getValidTick): commands must run
# at least ~96 ticks after the demo starts, earlier ticks may be skipped.
MIN_TICK = 96
PROGRESS_STEP = 32  # ticks between progress markers (clipforge uses 32)
SPEC_REPEAT_TICKS = 8  # spectate again a few ticks after the seek (clipforge)
QUIT_DELAY_TICKS = 64  # CS Demo Manager quits 64 ticks after the last sequence
HLAE_PIXEL_FORMAT = "bgr24"  # what HLAE feeds FFmpeg for the screen stream (AfxOutStreams.cpp)

# CS Demo Manager create-cs2-video-json-file.ts "mandatoryCommands" (HUD noise off).
CLEAN_HUD = [
    "cl_hud_telemetry_frametime_show 0",
    "cl_hud_telemetry_net_misdelivery_show 0",
    "cl_hud_telemetry_ping_show 0",
    "cl_hud_telemetry_serverrecvmargin_graph_show 0",
    "cl_trueview_show_status 0",
    "r_show_build_info 0",
]


def slash(p: str | Path) -> str:
    """Forward slashes: the CS2 console and HLAE accept them, and they need no escaping."""
    return str(p).replace("\\", "/")


def even(n: float) -> int:
    n = int(round(n))
    return n - (n % 2)


# --------------------------------------------------------------------------- ffmpeg


def encoder_args(encoder: str, *, nvenc_preset="p5", nvenc_cq=19, x264_preset="veryfast", x264_crf=18) -> list[str]:
    if encoder == "h264_nvenc":
        # clipforge render.rs codec_args (NVENC, constant quality VBR)
        return ["-c:v", "h264_nvenc", "-preset", nvenc_preset, "-tune", "hq", "-rc", "vbr",
                "-cq", str(nvenc_cq), "-b:v", "0", "-pix_fmt", "yuv420p"]  # fmt: skip
    if encoder == "libx264":
        return ["-c:v", "libx264", "-preset", x264_preset, "-crf", str(x264_crf), "-pix_fmt", "yuv420p"]
    raise ValueError(f"unsupported encoder {encoder!r}")


def output_size(orientation: str, width: int, height: int) -> tuple[int, int]:
    if orientation == "vertical":
        # TODO(phase 5): real vertical framing; for now a centre crop scaled to 9:16.
        return height, even(height * 16 / 9)
    return width, height


def video_filter(orientation: str, width: int, height: int) -> str:
    vf = ["setsar=sar=1/1"]  # HLAE's own ffmpeg template starts with this filter
    if orientation == "vertical":
        ow, oh = output_size(orientation, width, height)
        vf += [f"crop={even(height * 9 / 16)}:{height}", f"scale={ow}:{oh}:flags=lanczos"]
    return ",".join(vf)


def ffmpeg_template_parts(ffmpeg_exe: str | Path, out_file: str | Path, enc: list[str], vf: str) -> list[str]:
    """Command line of the HLAE ``ffmpegEx`` setting, in console-sized parts.

    Placeholders are HLAE's (shared/AfxOutStreams.cpp): {QUOTE} {PIXEL_FORMAT}
    {FRAMERATE} {WIDTH} {HEIGHT}. Like clipforge (ffmpeg.rs hlae_setting) the line
    is set with ``options`` + several ``options+`` because console commands have
    a length limit.
    """
    parts = [
        f"{{QUOTE}}{slash(ffmpeg_exe)}{{QUOTE}} -hide_banner -loglevel warning -y -f rawvideo -pixel_format {{PIXEL_FORMAT}}",
        " -framerate {FRAMERATE} -video_size {WIDTH}x{HEIGHT} -i pipe:0",
        f" -vf {vf}",
        " " + " ".join(enc),
        f" {{QUOTE}}{slash(out_file)}{{QUOTE}}",
    ]
    for p in parts:
        if '"' in p:
            raise ValueError(f"double quotes are not allowed in console arguments: {p!r}")
        cfg_value(p.replace("{QUOTE}", ""), "ffmpeg setting", max_len=1000)
    return parts


def render_template(parts: list[str], *, ffmpeg_exe: str = "", width: int, height: int, fps: int,
                    pixel_format: str = HLAE_PIXEL_FORMAT) -> str:  # fmt: skip
    """What HLAE executes for an ffmpegEx setting (mirror of AfxOutStreams.cpp replacements)."""
    s = "".join(parts)
    for k, v in {
        "{FFMPEG_PATH}": ffmpeg_exe,
        "{PIXEL_FORMAT}": pixel_format,
        "{FRAMERATE}": str(fps),
        "{WIDTH}": str(width),
        "{HEIGHT}": str(height),
        "{QUOTE}": '"',
    }.items():
        s = s.replace(k, v)
    return s.replace("{{", "{").replace("}}", "}")


def hlae_setting_commands(name: str, parts: list[str]) -> list[str]:
    cmds = [f'mirv_streams settings add ffmpegEx {name} ""', f'mirv_streams settings edit {name} options "{parts[0]}"']
    cmds += [f'mirv_streams settings edit {name} options+ "{p}"' for p in parts[1:]]
    return cmds


# --------------------------------------------------------------------------- launch


def cs2_cmdline(demo_path: str | Path, width: int, height: int, extra: str = "") -> str:
    """CS2 command line (CSDM: -insecure -novid +playdemo -width -height -sw; clipforge adds -condebug)."""
    args = ["-steam", "-insecure", "-novid", "-console", "-condebug", "-sw",
            "-width", str(width), "-height", str(height),
            "+playdemo", f'"{slash(demo_path)}"', "+exec", BOOT]  # fmt: skip
    if extra.strip():
        args.append(extra.strip())
    return " ".join(args)


def hook_dll(hlae_exe: str | Path) -> str:
    # HLAE ships the CS2 hook in the x64 subfolder (CSDM, clipforge)
    return str(PureWindowsPath(str(hlae_exe)).parent / "x64" / "AfxHookSource2.dll")


def hlae_argv(hlae_exe: str | Path, cs2_exe: str | Path, cmdline: str) -> list[str]:
    """HLAE invocation, as in CSDM start-counter-strike-with-hlae.ts (CS2 branch)."""
    return [
        str(hlae_exe),
        "-noGui", "-autoStart", "-noConfig", "-afxDisableSteamStorage",
        "-customLoader",
        "-hookDllPath", hook_dll(hlae_exe),
        "-programPath", str(cs2_exe),
        "-cmdLine", cmdline,
    ]  # fmt: skip


def cs2_paths(cs2_exe: str | Path) -> tuple[PureWindowsPath, PureWindowsPath]:
    """(cfg dir, console.log) of a CS2 install: .../game/bin/win64/cs2.exe -> .../game/csgo/{cfg,console.log}."""
    game = PureWindowsPath(str(cs2_exe)).parents[2]
    return game / "csgo" / "cfg", game / "csgo" / "console.log"


# --------------------------------------------------------------------------- cfg plan


@dataclass
class GameOptions:
    hud: str = "deathnotices"  # deathnotices | full | none
    player_voices: bool = False
    volume: float = 0.6
    record_audio: bool = True
    setup_lead_s: float = 1.0
    hide_demoui: bool = False


@dataclass
class ClipTicks:
    setup: int
    spec: int
    start: int
    end: int
    progress: list[int] = field(default_factory=list)


@dataclass
class CfgPlan:
    files: dict[str, str]  # cfg name (without .cfg) -> content
    ticks: dict[int, ClipTicks]  # clip id -> ticks
    order: list[int]  # clip ids in recording order
    outputs: dict[int, str]  # clip id -> video file written by HLAE's ffmpeg

    def stage(self, clip_id: int, stage: str) -> str:
        return f"{PREFIX}c{clip_id}_{stage}"


def clip_ticks(c: ClipSpec, tickrate: int, lead_s: float) -> ClipTicks:
    start = max(c.start_tick, MIN_TICK + SPEC_REPEAT_TICKS + 2)
    setup = max(MIN_TICK, start - max(int(round(lead_s * tickrate)), SPEC_REPEAT_TICKS + 2))
    end = max(c.end_tick, start + 1)
    return ClipTicks(
        setup=setup,
        spec=setup + SPEC_REPEAT_TICKS,
        start=start,
        end=end,
        progress=list(range(start + PROGRESS_STEP, end, PROGRESS_STEP)),
    )


# --------------------------------------------------------------------------- cfg safety
#
# Every cfg line is executed by the CS2 console (with HLAE's mirv_* commands, which
# can start processes through ffmpegEx settings). Text that is not ours (player
# names come from demo files and from API clients) must never reach a cfg line:
# players are spectated by slot only. As defence in depth, values that do go into
# a line pass a strict check, and every generated line must match an allowlist.

MAX_CFG_VALUE = 240
_UNSAFE_CHARS = re.compile(r'[\x00-\x1f\x7f";\\]')


def cfg_safe(value: str, *, max_len: int = MAX_CFG_VALUE) -> str:
    """Strip everything that could end or split a console command (control chars incl.
    CR/LF, quotes, semicolons, backslashes) and cap the length."""
    return _UNSAFE_CHARS.sub("", str(value))[:max_len]


def cfg_value(value: str, what: str, *, max_len: int = MAX_CFG_VALUE) -> str:
    """Like :func:`cfg_safe` but refuses instead of silently changing the value (paths)."""
    v = str(value)
    if v != cfg_safe(v, max_len=max_len):
        raise ValueError(f"{what} contains characters that are not allowed in a console command or is too long: {v!r}")
    return v


# What the plan builder emits; anything else in a cfg means a bug or an injection.
_EXEC = r"exec csdemo_rec_[A-Za-z0-9_]+"
ALLOWED_LINES = [re.compile(p) for p in (
    r"spec_player [0-9]{1,3}",
    r"spec_mode [0-9]",
    r"spec_show_xray [01]",
    r"demo_gototick [0-9]+",
    r'mirv_cmd addAtTick [0-9]+ "' + _EXEC + '"',
    r"mirv_cmd clear",
    r"mirv_deathmsg clear",
    r"mirv_deathmsg localPlayer (default|x[0-9]{1,20})",
    r"mirv_streams record (start|end)",
    r"mirv_streams record (fps|startMovieWav|screen enabled) [0-9]+",
    r"mirv_streams record screen settings csdemo_c[0-9]+",
    r'mirv_streams record name "[^"]*"',
    r'mirv_streams settings add ffmpegEx csdemo_c[0-9]+ ""',
    r'mirv_streams settings edit csdemo_c[0-9]+ options\+? "[^"]*"',
    r"sv_cheats 1",
    r"volume [0-9.]+",
    r"engine_no_focus_sleep 0",
    r"snd_mute_losefocus 0",
    r"cl_hud_telemetry_[a-z_]+ 0",
    r"cl_trueview_show_status 0",
    r"r_show_build_info 0",
    r"tv_listen_voice_indices(_h)? -?[0-9]+",
    r"voice_enable [01]",
    r"cl_drawhud [01]",
    r"cl_draw_only_deathnotices [01]",
    r"demoui",
    r"quit",
    _EXEC,
)]  # fmt: skip


def check_cfg_files(files: dict[str, str]) -> None:
    """Final guard: every cfg line is one of the commands the builder emits, with no
    command separator or control character anywhere. Raises ValueError otherwise."""
    for name, body in files.items():
        if not re.fullmatch(r"csdemo_rec_[A-Za-z0-9_]+", name):
            raise ValueError(f"unexpected cfg name {name!r}")
        for line in body.split("\n"):
            if not line:
                continue
            if re.search(r"[\x00-\x1f\x7f;]", line) or len(line) > 1000:
                raise ValueError(f"cfg {name}: forbidden character in {line!r}")
            if not any(p.fullmatch(line) for p in ALLOWED_LINES):
                raise ValueError(f"cfg {name}: command not allowed: {line!r}")


def spec_command(c: ClipSpec, slot: int | None = None) -> str | None:
    """``spec_player <slot>``, or None when no slot is known.

    Spectating by name is never done: the name would be console input taken from
    the demo or from an API client (command injection into the CS2/HLAE console).
    """
    slot = c.spec_slot if slot is None else slot
    try:
        slot = int(slot) if slot is not None else 0
    except (TypeError, ValueError):
        slot = 0
    if not 0 < slot < 1000:
        return None
    return f"spec_player {slot}"


def _spec_lines(c: ClipSpec, slot: int | None = None) -> list[str]:
    cmd = spec_command(c, slot)
    return [cmd] if cmd else []


def pov_switches(c: ClipSpec, t: ClipTicks) -> list:
    """The clip's POV switches that fall inside its recording, clamped to it, without overlaps."""
    out, last = [], t.start
    for sw in c.effects.pov_switches if c.effects else ():
        a, b = max(sw.from_tick, t.start + 1, last + 1), min(sw.to_tick, t.end - 1)
        if b - a < 2:
            continue
        if spec_command(c, sw.slot or 0) is None:
            log.warning("clip %s: victim POV switch at tick %s skipped (no player slot for %s)",
                        c.id, sw.from_tick, cfg_safe(sw.steamid, max_len=20))  # fmt: skip
            continue
        out.append(type(sw)(a, b, sw.steamid, sw.slot, sw.name))
        last = b
    return out




def build_plan(
    batch: Batch,
    *,
    work_dir: str | Path,
    ffmpeg_exe: str | Path,
    enc: list[str],
    opts: GameOptions,
) -> CfgPlan:
    files: dict[str, str] = {}
    ticks: dict[int, ClipTicks] = {}
    outputs: dict[int, str] = {}
    clips = sorted(batch.clips, key=lambda c: (c.start_tick, c.id))
    order = [c.id for c in clips]
    plan = CfgPlan(files=files, ticks=ticks, order=order, outputs=outputs)

    settings: list[str] = []
    for c in clips:
        t = ticks[c.id] = clip_ticks(c, batch.tickrate, opts.setup_lead_s)
        if spec_command(c) is None:
            log.warning("clip %s: no player slot was resolved; recording without spec_player "
                        "(never by name)", c.id)  # fmt: skip
        take_dir = cfg_value(f"{slash(work_dir)}/c{int(c.id)}", "work dir")
        out = outputs[c.id] = f"{take_dir}/video.mp4"
        name = f"csdemo_c{c.id}"
        e = c.effects
        # Phase 5: with effects the frame is recorded as is (16:9) and reframed for
        # 9:16 in the finalize step (effects.post_plan); without (an older server)
        # the phase-2 centre crop runs inside the HLAE pipe.
        vf = video_filter(c.orientation, batch.width, batch.height) if e is None else video_filter("horizontal", batch.width, batch.height)
        parts = ffmpeg_template_parts(ffmpeg_exe, out, enc, vf)
        # all FFmpeg settings are created once, when playback starts
        settings += hlae_setting_commands(name, parts)
        fx = [] if e is None else setup_commands(e, c.steamid, default_hud=opts.hud, default_voice=opts.player_voices)
        files[plan.stage(c.id, "setup")] = "\n".join(
            [
                *(hud_commands(opts.hud) if e is None else fx),
                # CSDM: spec_mode 1 must come before spec_player
                "spec_mode 1",
                *_spec_lines(c),
            ]
        )
        files[plan.stage(c.id, "spec")] = "\n".join(["spec_mode 1", *_spec_lines(c)])
        # The start stage is self-sufficient (output, settings, camera): if a seek
        # lands a few ticks late and skips the setup stage, the clip is still right.
        files[plan.stage(c.id, "start")] = "\n".join(
            [
                f'mirv_streams record name "{take_dir}"',
                f"mirv_streams record screen settings {name}",
                f"mirv_streams record startMovieWav {1 if opts.record_audio else 0}",
                # slow motion: more frames per game second (HLAE fixed frame time = 1/fps)
                *([] if e is None else [f"mirv_streams record fps {rec_fps(batch.fps, e)}", *fx]),
                *_spec_lines(c),
                "mirv_streams record start",
            ]
        )
        for p in t.progress:
            files[f"{PREFIX}p_{p}"] = ""
        # Victim POV (or any other player) for part of the clip, then back.
        for k, sw in enumerate(pov_switches(c, t)):
            files[plan.stage(c.id, f"pov{k}")] = "\n".join(["spec_mode 1", *_spec_lines(c, sw.slot)])
            files[plan.stage(c.id, f"pov{k}b")] = "\n".join(["spec_mode 1", *_spec_lines(c)])

    def schedule(c: ClipSpec) -> list[str]:
        t = ticks[c.id]
        lines = [
            f'mirv_cmd addAtTick {t.setup} "exec {plan.stage(c.id, "setup")}"',
            f'mirv_cmd addAtTick {t.spec} "exec {plan.stage(c.id, "spec")}"',
            f'mirv_cmd addAtTick {t.start} "exec {plan.stage(c.id, "start")}"',
        ]
        lines += [f'mirv_cmd addAtTick {p} "exec {PREFIX}p_{p}"' for p in t.progress]
        for k, sw in enumerate(pov_switches(c, t)):
            lines.append(f'mirv_cmd addAtTick {sw.from_tick} "exec {plan.stage(c.id, f"pov{k}")}"')
            lines.append(f'mirv_cmd addAtTick {sw.to_tick} "exec {plan.stage(c.id, f"pov{k}b")}"')
        lines.append(f'mirv_cmd addAtTick {t.end} "exec {plan.stage(c.id, "end")}"')
        return lines

    def seek(c: ClipSpec) -> str:
        # Go one tick before the setup tick: spec_player on the same tick as
        # demo_gototick may be ignored since an October 2025 CS2 update (CSDM #1238).
        return f"demo_gototick {max(1, ticks[c.id].setup - 1)}"

    for i, c in enumerate(clips):
        end = ["mirv_streams record end"]
        if c.effects is not None and rec_fps(batch.fps, c.effects) != batch.fps:
            end.append(f"mirv_streams record fps {batch.fps}")
        if i + 1 < len(clips):
            nxt = clips[i + 1]
            end += ["mirv_cmd clear", *schedule(nxt), seek(nxt)]
        else:
            end += ["mirv_cmd clear", f'mirv_cmd addAtTick {ticks[c.id].end + QUIT_DELAY_TICKS} "exec {QUIT}"']
        files[plan.stage(c.id, "end")] = "\n".join(end)

    voices = "-1" if opts.player_voices else "0"
    go = [
        "sv_cheats 1",
        f"volume {opts.volume:g}",
        # keep rendering/sound when the window is not focused (clipforge)
        "engine_no_focus_sleep 0",
        "snd_mute_losefocus 0",
        *CLEAN_HUD,
        f"tv_listen_voice_indices {voices}",
        f"tv_listen_voice_indices_h {voices}",
        "spec_show_xray 0",
        *hud_commands(opts.hud),
        "mirv_streams record screen enabled 1",
        *settings,
        f"mirv_streams record fps {batch.fps}",
        f"mirv_streams record startMovieWav {1 if opts.record_audio else 0}",
    ]
    if opts.hide_demoui:
        go.append("demoui")
    if clips:
        go += ["mirv_cmd clear", *schedule(clips[0]), seek(clips[0])]
    files[GO] = "\n".join(go)
    # Runs at launch (+exec), before the demo has loaded: only schedule the start.
    files[BOOT] = "\n".join(["mirv_cmd clear", f'mirv_cmd addAtTick {MIN_TICK} "exec {GO}"'])
    files[QUIT] = "quit"
    check_cfg_files(files)
    return plan


def parse_markers(text: str) -> list[str]:
    return MARKER_RE.findall(text)
