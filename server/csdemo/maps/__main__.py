"""Radar image setup.

    python -m csdemo.maps fetch                 # download radars of the default pool
    python -m csdemo.maps fetch --all           # every map in map_data.json
    python -m csdemo.maps fetch --from-dir D    # copy PNGs you extracted from your own CS2 install
    python -m csdemo.maps list                  # show which radars are installed

Images go to ``$CSDEMO_DATA_DIR/radars`` (override with --dest) and are served by
the API at ``/api/maps/<map>/radar``.  They are Valve's property and are
therefore downloaded/extracted on the owner's machine instead of being
committed.  See server/docs/radars.md.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
from pathlib import Path

from . import DEFAULT_POOL, all_maps

DEFAULT_BASE_URL = "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/radars"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_BYTES = 20 * 1024 * 1024


def radar_dir(dest: str | None) -> Path:
    if dest:
        return Path(dest)
    from csdemo.api.config import get_settings

    return get_settings().data_dir / "radars"


def wanted_files(maps: list[str]) -> list[str]:
    info = all_maps()
    out = []
    for m in maps:
        e = info.get(m)
        if not e:
            print(f"unknown map {m!r} (not in map_data.json)", file=sys.stderr)
            continue
        for key in ("radar", "radar_lower"):
            if e.get(key):
                out.append(e[key])
    return out


def _download(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "csdemo-radar-fetch"})
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - https URL from config
        body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES or not body.startswith(PNG_MAGIC):
        raise ValueError("not a PNG (or too large)")
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(body)
    tmp.replace(dest)


def cmd_fetch(args) -> int:
    dest = radar_dir(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    maps = sorted(all_maps()) if args.all else (args.maps or list(DEFAULT_POOL))
    failed = 0
    for fname in wanted_files(maps):
        target = dest / fname
        if target.exists() and not args.force:
            print(f"have  {fname}")
            continue
        if args.from_dir:
            src = Path(args.from_dir) / fname
            alt = Path(args.from_dir) / fname.replace("_psd.png", ".png")
            src = src if src.exists() else alt
            if not src.exists():
                print(f"miss  {fname} (not in {args.from_dir})", file=sys.stderr)
                failed += 1
                continue
            if not src.read_bytes()[:8] == PNG_MAGIC:
                print(f"skip  {src} is not a PNG", file=sys.stderr)
                failed += 1
                continue
            shutil.copyfile(src, target)
            print(f"copy  {fname}")
            continue
        url = f"{args.base_url.rstrip('/')}/{fname}"
        try:
            _download(url, target)
            print(f"got   {fname}")
        except Exception as e:  # noqa: BLE001
            print(f"FAIL  {fname}: {e}", file=sys.stderr)
            failed += 1
    print(f"radars in {dest}")
    return 1 if failed else 0


def cmd_list(args) -> int:
    dest = radar_dir(args.dest)
    for m, e in sorted(all_maps().items()):
        files = [e.get("radar"), e.get("radar_lower")]
        have = [f for f in files if f and (dest / f).exists()]
        print(f"{m:20} {'ok' if len(have) == len([f for f in files if f]) else 'missing':8} {' '.join(have)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m csdemo.maps")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download or copy radar images")
    f.add_argument("maps", nargs="*", help=f"maps (default: {' '.join(DEFAULT_POOL)})")
    f.add_argument("--all", action="store_true", help="every map in map_data.json")
    f.add_argument("--dest", help="target directory (default: $CSDEMO_DATA_DIR/radars)")
    f.add_argument("--base-url", default=DEFAULT_BASE_URL)
    f.add_argument("--from-dir", help="copy <map>_radar_psd.png files from this directory instead of downloading")
    f.add_argument("--force", action="store_true", help="overwrite existing files")
    f.set_defaults(fn=cmd_fetch)
    ls = sub.add_parser("list", help="show installed radars")
    ls.add_argument("--dest")
    ls.set_defaults(fn=cmd_list)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
