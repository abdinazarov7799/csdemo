"""On-disk tick artifacts, one directory per match (NOT in Postgres).

    <CSDEMO_DATA_DIR>/analytics/<match_id>/
        meta.json            format version, replay rate, sizes
        ticks.npz.zst        full-rate player arrays (quantised), for recomputing metrics
        events.json.zst      shots, blinds, grenades, bomb, kill positions, economy
        replay/<round>.json.gz   ready-to-serve replay payload per round (served with
                                 Content-Encoding: gzip, so the API never re-encodes)
"""

from __future__ import annotations

import gzip
import io
import json
import shutil
from pathlib import Path

import numpy as np
import zstandard
from pydantic_settings import BaseSettings, SettingsConfigDict

from .extract import TickData

FORMAT_VERSION = 1


class AnalyticsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CSDEMO_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    # Replay frame rate (frames per second, divides 64): 4, 8, 16 or 32.
    replay_hz: int = 8
    # Keep the full-rate tick arrays (~5-15 MB per match) so metrics can be
    # recomputed later with `python -m csdemo.analytics recompute`.
    keep_full_ticks: bool = True
    # Set to false to skip tick extraction entirely (parse is then ~2x faster).
    tick_analytics: bool = True


def get_analytics_settings() -> AnalyticsSettings:
    # Not cached: cheap, and tests / CLIs change the environment between calls.
    return AnalyticsSettings()


def match_dir(match_id: int, root: Path | None = None) -> Path:
    root = root or get_analytics_settings().data_dir
    return Path(root) / "analytics" / str(int(match_id))


# --------------------------------------------------------------------------- tick arrays

# array -> (stored dtype, scale); stored = round(value * scale)
_QUANT = {
    "x": (np.int32, 1), "y": (np.int32, 1), "z": (np.int32, 1),
    "yaw": (np.int16, 100), "pitch": (np.int16, 100),
    "vx": (np.int16, 1), "vy": (np.int16, 1), "vz": (np.int16, 1),
    "duck": (np.uint8, 100),
}  # fmt: skip


def _zstd_bytes(raw: bytes, level: int = 10) -> bytes:
    return zstandard.ZstdCompressor(level=level, threads=-1).compress(raw)


def _unzstd(raw: bytes) -> bytes:
    return zstandard.ZstdDecompressor().decompress(raw, max_output_size=2 << 30)


def save_ticks(td: TickData, path: Path) -> int:
    arrays = {"ticks": td.ticks}
    for name, arr in td.a.items():
        if name in _QUANT:
            dt, sc = _QUANT[name]
            v = np.nan_to_num(arr.astype(np.float64) * sc, nan=np.iinfo(dt).min if dt != np.uint8 else 0)
            info = np.iinfo(dt)
            arrays[name] = np.clip(np.round(v), info.min, info.max).astype(dt)
            if dt != np.uint8:
                arrays[f"{name}__nan"] = np.isnan(arr)
        else:
            arrays[name] = arr
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    meta = {"players": td.players, "weapons": td.weapons, "tickrate": td.tickrate}
    blob = _zstd_bytes(json.dumps(meta).encode() + b"\n" + buf.getvalue())
    path.write_bytes(blob)
    return len(blob)


def load_ticks(path: Path) -> TickData:
    raw = _unzstd(path.read_bytes())
    head, _, body = raw.partition(b"\n")
    meta = json.loads(head)
    z = np.load(io.BytesIO(body))
    a = {}
    for name in z.files:
        if name == "ticks" or name.endswith("__nan"):
            continue
        arr = z[name]
        if name in _QUANT:
            _, sc = _QUANT[name]
            f = arr.astype(np.float32) / sc
            if f"{name}__nan" in z.files:
                f[z[f"{name}__nan"]] = np.nan
            arr = f
        a[name] = arr
    return TickData(ticks=z["ticks"], players=meta["players"], a=a, weapons=meta["weapons"], tickrate=meta["tickrate"])


# --------------------------------------------------------------------------- json blobs


def save_json_zst(obj, path: Path) -> int:
    blob = _zstd_bytes(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode())
    path.write_bytes(blob)
    return len(blob)


def load_json_zst(path: Path):
    return json.loads(_unzstd(path.read_bytes()))


def save_replay_round(payload: dict, path: Path) -> tuple[int, int]:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    gz = gzip.compress(raw, compresslevel=9, mtime=0)
    path.write_bytes(gz)
    return len(raw), len(gz)


def write_artifacts(match_id: int, td: TickData, events: dict, replays: dict[int, dict], root: Path | None = None,
                    keep_full_ticks: bool = True, replay_hz: int = 8) -> dict:  # fmt: skip
    """Atomically (re)write the artifact directory of a match. Returns size info."""
    final = match_dir(match_id, root)
    tmp = final.with_name(f"{final.name}.tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "replay").mkdir(parents=True)
    info: dict = {"format": FORMAT_VERSION, "replay_hz": replay_hz, "rounds": {}}
    if keep_full_ticks:
        info["ticks_bytes"] = save_ticks(td, tmp / "ticks.npz.zst")
    info["events_bytes"] = save_json_zst(events, tmp / "events.json.zst")
    for n, payload in replays.items():
        raw, gz = save_replay_round(payload, tmp / "replay" / f"{n}.json.gz")
        info["rounds"][str(n)] = {"json_bytes": raw, "gzip_bytes": gz}
    (tmp / "meta.json").write_text(json.dumps(info))
    if final.exists():
        shutil.rmtree(final)
    tmp.rename(final)
    return info


def delete_artifacts(match_id: int, root: Path | None = None) -> None:
    d = match_dir(match_id, root)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
