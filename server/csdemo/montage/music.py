"""Music uploads: validated by ffprobe (container + codec), never by the file extension."""

from __future__ import annotations

import re
from pathlib import Path

from .compose import ComposeError, probe

# ffprobe format_name -> stored extension. "mov,mp4,m4a,..." covers M4A/AAC-in-MP4.
FORMATS = {"mov": "m4a", "mp4": "m4a", "m4a": "m4a", "mp3": "mp3", "ogg": "ogg", "wav": "wav", "aac": "aac"}
CODECS = {
    "aac", "mp3", "vorbis", "opus", "flac",
    "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8",
}  # fmt: skip
MIN_SECONDS, MAX_SECONDS = 1.0, 30 * 60


class MusicError(ValueError):
    pass


def validate(ffprobe: str, path: Path) -> dict:
    """Return {format, ext, codec, duration_s} or raise MusicError (a user-facing reason)."""
    try:
        info = probe(ffprobe, path)
    except ComposeError as e:
        raise MusicError("not an audio file (ffprobe could not read it)") from e
    names = [n.strip() for n in (info["format_name"] or "").split(",") if n.strip()]
    ext = next((FORMATS[n] for n in names if n in FORMATS), None)
    if ext is None:
        raise MusicError(f"unsupported container {info['format_name'] or '?'} (AAC/M4A, MP3, OGG or WAV expected)")
    if not info["has_audio"]:
        raise MusicError("the file has no audio stream")
    if info["audio_codec"] not in CODECS:
        raise MusicError(f"unsupported audio codec {info['audio_codec']}")
    # a cover picture (attached_pic) is fine, a real video stream is not
    if info["has_video"]:
        raise MusicError("the file contains video; upload an audio file")
    dur = float(info["duration_s"] or 0)
    if not dur:
        # ADTS AAC / some WAVs report the duration per stream only
        dur = max((float(s.get("duration") or 0) for s in info["streams"] if s.get("codec_type") == "audio"), default=0)
    if dur < MIN_SECONDS:
        raise MusicError("the track is shorter than 1 second")
    if dur > MAX_SECONDS:
        raise MusicError("the track is longer than 30 minutes")
    return {"format": names[0], "ext": ext, "codec": info["audio_codec"], "duration_s": dur}


def display_name(filename: str | None) -> str:
    stem = Path(filename or "music").stem
    stem = re.sub(r"[\x00-\x1f\x7f]", "", stem).strip()
    return stem[:200] or "music"
