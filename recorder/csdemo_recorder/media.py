"""FFmpeg/ffprobe helpers: MP4 completeness check, audio mux + faststart, probing."""

from __future__ import annotations

import json
import struct
import subprocess
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def mp4_complete(path: Path) -> bool:
    """True when the MP4 has its moov box (ffmpeg writes it when the encode is finalized)."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            pos, seen = 0, set()
            while pos + 8 <= size:
                f.seek(pos)
                hdr = f.read(8)
                if len(hdr) < 8:
                    return False
                box_size, box_type = struct.unpack(">I4s", hdr)
                if box_size == 1:
                    box_size = struct.unpack(">Q", f.read(8))[0]
                elif box_size == 0:
                    box_size = size - pos
                if box_size < 8:
                    return False
                seen.add(box_type)
                pos += box_size
            return pos == size and b"moov" in seen and b"ftyp" in seen
    except OSError:
        return False


def probe(ffprobe: str, path: Path) -> dict:
    out = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW, check=True,
    ).stdout  # fmt: skip
    data = json.loads(out)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    return {
        "duration_s": float(data.get("format", {}).get("duration") or 0) or None,
        "width": v.get("width"),
        "height": v.get("height"),
        "codec": v.get("codec_name"),
        "fps": v.get("avg_frame_rate"),
        "has_audio": a is not None,
    }


def find_wav(take_dir: Path) -> Path | None:
    wavs = sorted(take_dir.rglob("*.wav"), key=lambda p: p.stat().st_mtime) if take_dir.exists() else []
    return wavs[-1] if wavs else None


def finalize(ffmpeg: str, video: Path, wav: Path | None, dest: Path, audio_bitrate: str = "192k") -> Path:
    """Mux the HLAE video with its WAV (AAC) and move the moov atom to the front (+faststart).

    The video stream is copied, never re-encoded. Writes ``dest`` via a temp name.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.mp4")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video)]
    if wav is not None:
        cmd += ["-i", str(wav), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", audio_bitrate, "-shortest"]
    else:
        cmd += ["-map", "0", "-c", "copy"]
    cmd += ["-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, creationflags=NO_WINDOW)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg mux failed: {r.stderr.strip()[-500:]}")
    tmp.replace(dest)
    return dest


def finalize_post(ffmpeg: str, video: Path, wav: Path | None, dest: Path, graph: str, enc: list[str],
                  audio_bitrate: str = "192k") -> Path:  # fmt: skip
    """Phase 5: re-encode with a post-processing graph (slow motion, 9:16 reframing).

    ``graph`` comes from effects.post_plan and has the outputs [v] and, when a
    WAV is given, [a]. The video encoder is the recorder's (NVENC or libx264).
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.mp4")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video)]
    if wav is not None:
        cmd += ["-i", str(wav)]
    cmd += ["-filter_complex", graph, "-map", "[v]"]
    if wav is not None:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", audio_bitrate, "-ar", "48000"]
    cmd += [*enc, "-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, creationflags=NO_WINDOW)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg post-processing failed: {r.stderr.strip()[-800:]}")
    tmp.replace(dest)
    return dest
