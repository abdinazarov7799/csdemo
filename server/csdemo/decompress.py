"""Decompression of uploaded demos (.dem, .dem.gz, .dem.zst, .dem.bz2)."""

from __future__ import annotations

import bz2
import gzip
import shutil
from pathlib import Path

DEMO_MAGIC = b"PBDEMS2\x00"
_GZIP = b"\x1f\x8b"
_BZ2 = b"BZh"
_ZSTD = b"\x28\xb5\x2f\xfd"
CHUNK = 1 << 20


class InvalidDemoError(ValueError):
    pass


def sniff(path: Path) -> str:
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(DEMO_MAGIC):
        return "dem"
    if head.startswith(_GZIP):
        return "gz"
    if head.startswith(_BZ2):
        return "bz2"
    if head.startswith(_ZSTD):
        return "zst"
    return "unknown"


def decompress_to(src: Path, dst: Path, max_bytes: int | None = None) -> Path:
    """Decompress ``src`` (detected by magic bytes, not extension) into ``dst``.

    If ``src`` is already a plain demo it is copied.  Raises InvalidDemoError if
    the result is not a CS2 (Source 2) demo or exceeds ``max_bytes``.
    """
    src, dst = Path(src), Path(dst)
    kind = sniff(src)
    if kind == "unknown":
        raise InvalidDemoError("unsupported file: expected .dem, .dem.gz, .dem.zst or .dem.bz2")
    if kind == "dem":
        if src.resolve() != dst.resolve():
            shutil.copyfile(src, dst)
    else:
        if kind == "gz":
            fin = gzip.open(src, "rb")
        elif kind == "bz2":
            fin = bz2.open(src, "rb")
        else:
            import zstandard

            fin = zstandard.ZstdDecompressor().stream_reader(open(src, "rb"), closefd=True)
        written = 0
        with fin, open(dst, "wb") as fout:
            while True:
                chunk = fin.read(CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if max_bytes is not None and written > max_bytes:
                    raise InvalidDemoError("decompressed demo exceeds size limit")
                fout.write(chunk)
    with open(dst, "rb") as f:
        if not f.read(8).startswith(DEMO_MAGIC):
            raise InvalidDemoError("not a CS2 demo (missing PBDEMS2 header; CS:GO demos are not supported)")
    return dst
