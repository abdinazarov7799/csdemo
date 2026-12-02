"""FFmpeg composition of recorded segments into one MP4 (runs in the parse worker).

Segments arrive already finished by the recorder (effects, slow motion and 9:16
framing applied, AAC audio). Here they are normalised (size, fps, 48 kHz stereo),
joined with hard cuts (concat) or crossfades (xfade + acrossfade), and the
optional music track is trimmed to the montage length, faded and mixed in.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


class ComposeError(RuntimeError):
    pass


def probe(ffprobe: str, path: Path) -> dict:
    r = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    if r.returncode != 0:
        raise ComposeError(f"ffprobe failed for {path.name}: {r.stderr.strip()[-300:]}")
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    dur = float(fmt.get("duration") or 0)
    if v is not None and v.get("duration"):
        dur = min(dur, float(v["duration"])) if dur else float(v["duration"])
    return {
        "duration_s": dur,
        "width": v.get("width") if v else None,
        "height": v.get("height") if v else None,
        "fps": v.get("avg_frame_rate") if v else None,
        "has_video": v is not None,
        "has_audio": a is not None,
        "audio_codec": a.get("codec_name") if a else None,
        "format_name": fmt.get("format_name") or "",
        "streams": streams,
    }


@dataclass
class MusicMix:
    path: Path
    offset_s: float = 0.0
    volume: float = 0.8
    fade_in_s: float = 1.0
    fade_out_s: float = 2.0


@dataclass
class ComposePlan:
    args: list[str]
    duration_s: float
    transition_s: float


def _f(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


def build_compose(
    inputs: list[tuple[Path, float, bool]],  # (file, duration s, has audio)
    out: Path,
    *,
    ffmpeg: str = "ffmpeg",
    width: int,
    height: int,
    fps: int,
    transition: str = "crossfade",
    transition_s: float = 0.5,
    game_volume: float = 1.0,
    duck: bool = False,
    music: MusicMix | None = None,
    x264_preset: str = "veryfast",
    crf: int = 20,
) -> ComposePlan:
    """FFmpeg argv for the montage. Pure (unit-tested); the expected duration is returned too."""
    if not inputs:
        raise ComposeError("nothing to compose")
    n = len(inputs)
    durs = [max(d, 0.1) for _, d, _ in inputs]
    t = 0.0
    if transition == "crossfade" and n > 1:
        t = min(transition_s, 0.45 * min(durs))
    total = sum(durs) - t * (n - 1)

    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    for p, _, _ in inputs:
        args += ["-i", str(p)]
    if music is not None:
        # loop a short track; start at the chosen offset
        args += ["-stream_loop", "-1"]
        if music.offset_s > 0:
            args += ["-ss", _f(music.offset_s)]
        args += ["-i", str(music.path)]

    g: list[str] = []
    for i, (_, _, has_audio) in enumerate(inputs):
        d = durs[i]
        g.append(
            f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps},format=yuv420p,"
            f"trim=end={_f(d)},setpts=PTS-STARTPTS,settb=AVTB[v{i}]"
        )
        src = f"[{i}:a]aresample=48000," if has_audio else "anullsrc=r=48000:cl=stereo,"
        # audio exactly as long as the video, so cuts stay in sync
        g.append(
            f"{src}aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"apad,atrim=end={_f(d)},asetpts=PTS-STARTPTS,volume={_f(game_volume)}[a{i}]"
        )
    if n == 1:
        g += ["[v0]null[vc]", "[a0]anull[ac]"]
    elif t > 0:
        prev_v, prev_a, acc = "v0", "a0", durs[0]
        for k in range(1, n):
            ov, oa = ("vc", "ac") if k == n - 1 else (f"x{k}", f"y{k}")
            g.append(f"[{prev_v}][v{k}]xfade=transition=fade:duration={_f(t)}:offset={_f(acc - t)}[{ov}]")
            g.append(f"[{prev_a}][a{k}]acrossfade=d={_f(t)}:c1=tri:c2=tri[{oa}]")
            prev_v, prev_a = ov, oa
            acc += durs[k] - t
    else:
        g.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vc][ac]")

    if music is not None:
        fi = min(music.fade_in_s, total / 2)
        fo = min(music.fade_out_s, total / 2)
        m = (
            f"[{n}:a]aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"atrim=end={_f(total)},asetpts=PTS-STARTPTS,volume={_f(music.volume)}"
        )
        if fi > 0:
            m += f",afade=t=in:st=0:d={_f(fi)}"
        if fo > 0:
            m += f",afade=t=out:st={_f(max(total - fo, 0))}:d={_f(fo)}"
        g.append(m + "[m]")
        if duck:
            g.append("[ac]asplit=2[ac1][sc]")
            g.append("[m][sc]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[md]")
            g.append("[ac1][md]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]")
        else:
            g.append("[ac][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]")
    else:
        g.append("[ac]anull[aout]")

    args += [
        "-filter_complex", ";".join(g),
        "-map", "[vc]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", x264_preset, "-crf", str(crf), "-pix_fmt", "yuv420p", "-r", str(fps),
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-t", _f(total), "-movflags", "+faststart", str(out),
    ]  # fmt: skip
    return ComposePlan(args, total, t)


def compose(inputs: list[Path], out: Path, *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", timeout: int = 3600,
            **kw) -> dict:  # fmt: skip
    """Compose ``inputs`` into ``out`` (written via a temporary name). Returns ffprobe info of the result."""
    probed = []
    for p in inputs:
        info = probe(ffprobe, p)
        if not info["has_video"] or info["duration_s"] <= 0:
            raise ComposeError(f"segment {p.name} has no video")
        probed.append((p, info["duration_s"], info["has_audio"]))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    plan = build_compose(probed, tmp, ffmpeg=ffmpeg, **kw)
    r = subprocess.run(plan.args, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise ComposeError(f"ffmpeg failed: {r.stderr.strip()[-800:]}")
    tmp.replace(out)
    info = probe(ffprobe, out)
    info["expected_duration_s"] = plan.duration_s
    info.pop("streams", None)
    return info
