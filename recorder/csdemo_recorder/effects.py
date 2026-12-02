"""Per-clip effects (phase 5): HLAE/CS2 console commands and the FFmpeg post-processing graph.

Everything here is pure (no I/O) and unit-tested. Sources for every console
command are listed in DESIGN.md ("Effects"); in short:

* HUD:        ``cl_drawhud`` / ``cl_draw_only_deathnotices`` (CS Demo Manager
              create-cs2-video-json-file.ts, clipforge render.rs).
* X-ray:      ``spec_show_xray 0|1`` (CSDM, same file; clipforge).
* Kill feed:  ``mirv_deathmsg localPlayer x<steamid64>`` marks the POV player as
              the "local" player, so CS2 highlights his kills (HLAE
              AfxHookSource2/DeathMsg.cpp + shared/MirvDeathMsgFilter.cpp;
              CSDM uses the filter form ``attackerIsLocal=1`` for the same effect).
              ``mirv_deathmsg clear`` removes notices left over from before a seek.
* Voice:      ``voice_enable`` + ``tv_listen_voice_indices[_h]`` bit masks
              (CSDM json-actions-file-generator.ts enable/disablePlayerVoices).
* Slow motion: HLAE records with a fixed frame time of 1/``mirv_streams record fps``
              game seconds (AfxHookSource2/RenderSystemDX11Hooks.cpp sets
              host_framerate to that value while recording). Recording at
              fps/speed and stretching the timestamps afterwards (setpts, atempo)
              gives smooth slow motion with no duplicated frames. clipforge does
              the same (rec_fps = fps*3 when slow-mo is on, render.rs).
* Victim POV: ``spec_mode 1`` + ``spec_player <slot>`` at a tick (CSDM camera
              actions; the slot is user id + 1).
* 9:16:       post-processing (needs a full frame and a filter graph with ``;``,
              which we keep out of the console): crop centred on the crosshair
              (= screen centre in first-person POV) with the kill feed corner
              overlaid, or the whole frame letterboxed over a blurred copy.
"""

from __future__ import annotations

from dataclasses import dataclass, field

SPEEDS = (1.0, 0.5, 0.25)
MAX_REC_FPS = 480
HUD_MODES = ("full", "deathnotices", "none")


def even(n: float) -> int:
    n = int(round(n))
    return n - (n % 2)


@dataclass(frozen=True)
class PovSwitch:
    """Spectate another player (e.g. the victim) from ``from_tick`` until ``to_tick``."""

    from_tick: int
    to_tick: int
    steamid: str
    slot: int | None = None
    name: str = ""


@dataclass(frozen=True)
class ClipEffects:
    hud: str | None = None  # None: recorder default (RECORDER_HUD)
    xray: bool = False
    highlight_kills: bool = True
    voice: bool | None = None  # None: recorder default (RECORDER_PLAYER_VOICES)
    slowmo: str = "off"  # off | kill | all
    speed: float = 1.0
    kill_ticks: tuple[int, ...] = ()
    slowmo_before_s: float = 0.5
    slowmo_after_s: float = 0.5
    pov_switches: tuple[PovSwitch, ...] = ()
    framing: str = "crop"  # vertical only: crop | blur
    killfeed_overlay: bool = True  # vertical crop: keep the kill feed visible

    @classmethod
    def from_api(cls, d: dict | None) -> ClipEffects | None:
        """Options sent by the server for one clip (unknown keys are ignored)."""
        if d is None:
            return None
        speed = float(d.get("speed") or 1.0)
        if speed not in SPEEDS:
            speed = min(SPEEDS, key=lambda s: abs(s - speed))
        hud = d.get("hud")
        sw = []
        for p in d.get("pov_switches") or []:
            sw.append(PovSwitch(int(p["from_tick"]), int(p["to_tick"]), str(p.get("steamid") or ""),
                                p.get("slot"), str(p.get("name") or "")))  # fmt: skip
        slowmo = d.get("slowmo") or "off"
        return cls(
            hud=hud if hud in HUD_MODES else None,
            xray=bool(d.get("xray", False)),
            highlight_kills=bool(d.get("highlight_kills", True)),
            voice=None if d.get("voice") is None else bool(d["voice"]),
            slowmo=slowmo if slowmo in ("off", "kill", "all") else "off",
            speed=speed,
            kill_ticks=tuple(int(t) for t in d.get("kill_ticks") or ()),
            slowmo_before_s=float(d.get("slowmo_before_s", 0.5)),
            slowmo_after_s=float(d.get("slowmo_after_s", 0.5)),
            pov_switches=tuple(sorted(sw, key=lambda p: p.from_tick)),
            framing=d.get("framing") if d.get("framing") in ("crop", "blur") else "crop",
            killfeed_overlay=bool(d.get("killfeed_overlay", True)),
        )

    @property
    def slowed(self) -> bool:
        return self.speed < 1.0 and (self.slowmo == "all" or (self.slowmo == "kill" and bool(self.kill_ticks)))


def rec_fps(fps: int, e: ClipEffects | None) -> int:
    """Frame rate HLAE records at: fps/speed when slow motion is on (more real frames to stretch)."""
    if e is None or not e.slowed:
        return fps
    return min(int(round(fps / e.speed)), MAX_REC_FPS)


# --------------------------------------------------------------------------- console


def hud_commands(hud: str) -> list[str]:
    if hud == "none":
        return ["cl_drawhud 0"]
    return ["cl_drawhud 1", f"cl_draw_only_deathnotices {1 if hud == 'deathnotices' else 0}"]


def voice_commands(on: bool) -> list[str]:
    # CSDM enablePlayerVoices / disablePlayerVoices: all 64 user ids (two 32-bit masks)
    v = "-1" if on else "0"
    return [f"voice_enable {1 if on else 0}", f"tv_listen_voice_indices {v}", f"tv_listen_voice_indices_h {v}"]


def voice_mask(user_ids: list[int]) -> tuple[int, int]:
    """CSDM generatePlayerVoicesValues: (low, high) bit masks for the given user ids (slot - 1)."""
    lo = hi = 0
    for u in user_ids:
        if 0 <= u < 32:
            lo |= 1 << u
        elif 32 <= u < 64:
            hi |= 1 << (u - 32)
    # the convar is a signed int: bit 31 makes it negative
    if lo >= 1 << 31:
        lo -= 1 << 32
    if hi >= 1 << 31:
        hi -= 1 << 32
    return lo, hi


def deathmsg_commands(steamid: str, highlight: bool) -> list[str]:
    sid = "".join(ch for ch in str(steamid) if ch.isdigit())
    target = f"x{sid}" if highlight and sid else "default"
    return ["mirv_deathmsg clear", f"mirv_deathmsg localPlayer {target}"]


def setup_commands(e: ClipEffects, steamid: str, *, default_hud: str, default_voice: bool) -> list[str]:
    """Commands run before a clip records (setup stage) and again in its start stage."""
    return [
        *hud_commands(e.hud or default_hud),
        f"spec_show_xray {1 if e.xray else 0}",
        *voice_commands(default_voice if e.voice is None else e.voice),
        *deathmsg_commands(steamid, e.highlight_kills),
    ]


# --------------------------------------------------------------------------- post-processing


def speed_segments(e: ClipEffects | None, start_tick: int, end_tick: int, tickrate: float) -> list[tuple[float, float | None, float]]:
    """Constant-speed pieces of the recorded take: (start s, end s | None = till the end, speed)."""
    if e is None or not e.slowed:
        return [(0.0, None, 1.0)]
    if e.slowmo == "all":
        return [(0.0, None, e.speed)]
    total = max(end_tick - start_tick, 1) / tickrate
    wins: list[list[float]] = []
    for k in sorted(e.kill_ticks):
        t = (k - start_tick) / tickrate
        a, b = max(0.0, t - e.slowmo_before_s), min(total, t + e.slowmo_after_s)
        if b - a < 0.05:
            continue
        if wins and a <= wins[-1][1]:
            wins[-1][1] = max(wins[-1][1], b)
        else:
            wins.append([a, b])
    if not wins:
        return [(0.0, None, 1.0)]
    segs: list[tuple[float, float | None, float]] = []
    pos = 0.0
    for a, b in wins:
        if a - pos > 0.01:
            segs.append((pos, a, 1.0))
        segs.append((a, b, e.speed))
        pos = b
    if total - pos > 0.01:
        segs.append((pos, None, 1.0))
    else:
        a, _, s = segs[-1]
        segs[-1] = (a, None, s)
    return segs


def output_duration(segs: list[tuple[float, float | None, float]], take_s: float) -> float:
    return sum(((b if b is not None else take_s) - a) / s for a, b, s in segs)


def atempo(speed: float) -> str:
    """atempo accepts 0.5..100, chain it for slower speeds (clipforge render.rs stretch)."""
    parts, s = [], speed
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:g}")
    return ",".join(parts)


def _rng(a: float, b: float | None) -> str:
    return f"start={a:.4f}" + (f":end={b:.4f}" if b is not None else "")


def vertical_graph(src: str, out: str, in_w: int, in_h: int, out_w: int, out_h: int, framing: str, killfeed: bool) -> str:
    """9:16 from a 16:9 first-person frame.

    crop: a 9:16 window centred on the crosshair (the screen centre in POV), plus
    the kill-feed corner (top right of the game frame) scaled into the top of the
    vertical frame, because a centre crop would cut the kill feed off.
    blur: the whole frame fitted to the width, over a blurred, zoomed copy.
    """
    if framing == "blur":
        bw, bh = even(out_w / 4), even(out_h / 4)
        fg_h = even(in_h * out_w / in_w)
        return (
            f"[{src}]split=2[bg0][fg0];"
            f"[bg0]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},boxblur=8:2,"
            f"eq=brightness=-0.06,scale={out_w}:{out_h}[bg];"
            f"[fg0]scale={out_w}:{fg_h}:flags=lanczos[fg];"
            f"[bg][fg]overlay=0:{(out_h - fg_h) // 2},setsar=1[{out}]"
        )
    cw = even(in_h * 9 / 16)
    main = f"crop={cw}:{in_h}:{(in_w - cw) // 2}:0,scale={out_w}:{out_h}:flags=lanczos"
    if not killfeed:
        return f"[{src}]{main},setsar=1[{out}]"
    kw, kh = even(in_w * 0.36), even(in_h * 0.30)
    kfw = even(out_w * 0.62)
    kfh = even(kh * kfw / kw)
    x, y = out_w - kfw - even(out_w * 0.02), even(out_h * 0.05)
    return (
        f"[{src}]split=2[m0][k0];"
        f"[m0]{main}[m1];"
        f"[k0]crop={kw}:{kh}:{in_w - kw}:0,scale={kfw}:{kfh}:flags=lanczos[k1];"
        f"[m1][k1]overlay={x}:{y},setsar=1[{out}]"
    )


@dataclass
class PostPlan:
    graph: str | None  # None: nothing to do, copy the video stream
    out_w: int
    out_h: int
    segments: list[tuple[float, float | None, float]] = field(default_factory=list)


def post_plan(e: ClipEffects | None, *, orientation: str, in_w: int, in_h: int, out_w: int, out_h: int, fps: int,
              start_tick: int, end_tick: int, tickrate: float, has_audio: bool) -> PostPlan:  # fmt: skip
    """Filter graph for the recorder's finalize step (outputs [v] and, with audio, [a]).

    ``e is None`` (an older server) keeps the phase-2 behaviour: no post-processing.
    """
    segs = speed_segments(e, start_tick, end_tick, tickrate)
    if e is None:
        return PostPlan(None, out_w, out_h, segs)
    vertical = orientation == "vertical"
    if not vertical and len(segs) == 1 and segs[0][2] == 1.0:
        return PostPlan(None, out_w, out_h, segs)

    g: list[str] = []
    if len(segs) == 1:
        s = segs[0][2]
        g.append(f"[0:v]setpts=(PTS-STARTPTS)/{s:g},fps={fps}[vr]")
        if has_audio:
            g.append(f"[1:a]asetpts=PTS-STARTPTS{',' + atempo(s) if s < 1 else ''}[a]")
    else:
        n = len(segs)
        g.append(f"[0:v]split={n}" + "".join(f"[s{i}]" for i in range(n)))
        if has_audio:
            g.append(f"[1:a]asplit={n}" + "".join(f"[r{i}]" for i in range(n)))
        cat = ""
        for i, (a, b, s) in enumerate(segs):
            g.append(f"[s{i}]trim={_rng(a, b)},setpts=(PTS-STARTPTS)/{s:g}[v{i}]")
            cat += f"[v{i}]"
            if has_audio:
                fx = f",{atempo(s)}" if s < 1 else ""
                g.append(f"[r{i}]atrim={_rng(a, b)},asetpts=PTS-STARTPTS{fx}[a{i}]")
                cat += f"[a{i}]"
        if has_audio:
            g.append(f"{cat}concat=n={n}:v=1:a=1[vc][a]")
        else:
            g.append(f"{cat}concat=n={n}:v=1:a=0[vc]")
        g.append(f"[vc]fps={fps}[vr]")
    if vertical:
        g.append(vertical_graph("vr", "v", in_w, in_h, out_w, out_h, e.framing,
                                e.killfeed_overlay and (e.hud or "deathnotices") != "none"))  # fmt: skip
    else:
        g.append("[vr]setsar=1[v]")
    return PostPlan(";".join(g), out_w, out_h, segs)
