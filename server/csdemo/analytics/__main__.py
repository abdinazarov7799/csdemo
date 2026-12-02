"""Tick analytics maintenance.

    # matches parsed before tick analytics existed: re-run from a demo you still have
    python -m csdemo.analytics backfill --demo-dir D:/demos          # matched by SHA-256 of the uploaded file
    python -m csdemo.analytics backfill --match-id 12 --demo x.dem   # explicit (map name must match)
    python -m csdemo.analytics backfill                              # demos still in the upload dir

    # metric definitions changed: recompute from the stored full-rate tick files (no demo needed)
    python -m csdemo.analytics recompute [--match-id N]

    # offline: run extraction on a demo file and print timing / payload sizes (no DB)
    python -m csdemo.analytics inspect path/to/demo.dem [--out DIR]

Uses CSDEMO_DATABASE_URL / CSDEMO_DATA_DIR like the API.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
import time
from pathlib import Path

from csdemo.decompress import decompress_to

DEMO_PATTERNS = ("*.dem", "*.dem.gz", "*.dem.zst", "*.dem.bz2")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _run_on_demo(match_id: int, demo: Path, data: dict, check_map: str | None) -> dict:
    from .pipeline import build_analytics

    with tempfile.TemporaryDirectory() as td:
        dem = decompress_to(demo, Path(td) / "demo.dem")
        if check_map:
            from demoparser2 import DemoParser

            got = DemoParser(str(dem)).parse_header().get("map_name")
            if got != check_map:
                return {"status": "failed", "error": f"map mismatch: demo is {got}, match is {check_map}"}
        return build_analytics(str(dem), data, match_id)


def cmd_backfill(args) -> int:
    from sqlalchemy import select

    from csdemo.api.db import get_sessionmaker, init_db
    from csdemo.api.models import Match, MatchRaw
    from csdemo.api.models_analytics import MatchAnalytics

    from .pipeline import store_analytics

    init_db()
    Session = get_sessionmaker()
    todo: list[tuple[int, Path]] = []
    with Session() as s:
        matches = s.scalars(select(Match).where(Match.status == "parsed").order_by(Match.id)).all()
        have = {a.match_id for a in s.scalars(select(MatchAnalytics).where(MatchAnalytics.status == "ok"))}
        if args.match_id:
            if not args.demo:
                print("--match-id needs --demo", file=sys.stderr)
                return 2
            todo.append((args.match_id, Path(args.demo)))
        else:
            by_sha = {m.demo_sha256: m.id for m in matches if m.demo_sha256 and (args.force or m.id not in have)}
            for m in matches:
                if (args.force or m.id not in have) and m.upload_path and Path(m.upload_path).exists():
                    todo.append((m.id, Path(m.upload_path)))
            if args.demo_dir:
                files = sorted({p for pat in DEMO_PATTERNS for p in Path(args.demo_dir).rglob(pat)})
                print(f"hashing {len(files)} demo files in {args.demo_dir} ...")
                for f in files:
                    mid = by_sha.get(_sha256(f))
                    if mid is not None and all(mid != t[0] for t in todo):
                        todo.append((mid, f))
    if not todo:
        print("nothing to backfill")
        return 0
    failed = 0
    for mid, demo in todo:
        with Session() as s:
            m = s.get(Match, mid)
            raw = s.get(MatchRaw, mid)
            if m is None or raw is None:
                print(f"match {mid}: not found / no stored parse", file=sys.stderr)
                failed += 1
                continue
            data, map_name = raw.data, m.map
        t0 = time.monotonic()
        res = _run_on_demo(mid, demo, data, None if args.force else map_name)
        with Session() as s:
            store_analytics(s, mid, res)
            s.commit()
        print(f"match {mid} <- {demo}: {res['status']} {res.get('error') or ''} ({time.monotonic() - t0:.1f}s)")
        failed += res["status"] != "ok"
    return 1 if failed else 0


def cmd_recompute(args) -> int:
    from sqlalchemy import select

    from csdemo.api.db import get_sessionmaker, init_db
    from csdemo.api.models import Match, MatchRaw

    from .pipeline import recompute_from_artifacts, store_analytics

    init_db()
    Session = get_sessionmaker()
    with Session() as s:
        q = select(Match.id).where(Match.status == "parsed").order_by(Match.id)
        if args.match_id:
            q = q.where(Match.id == args.match_id)
        ids = list(s.scalars(q))
    failed = 0
    for mid in ids:
        with Session() as s:
            raw = s.get(MatchRaw, mid)
            if raw is None:
                continue
            res = recompute_from_artifacts(raw.data, mid)
            if res["status"] == "ok":
                store_analytics(s, mid, res)
                s.commit()
        print(f"match {mid}: {res['status']} {res.get('error') or ''}")
        failed += res["status"] != "ok"
    return 1 if failed else 0


def cmd_inspect(args) -> int:
    from csdemo.parser import parse_demo

    from .pipeline import build_analytics

    out = Path(args.out or tempfile.mkdtemp(prefix="csdemo-analytics-"))
    with tempfile.TemporaryDirectory() as td:
        dem = decompress_to(Path(args.demo), Path(td) / "demo.dem")
        t0 = time.monotonic()
        data = parse_demo(str(dem))
        t_parse = time.monotonic() - t0
        res = build_analytics(str(dem), data, 0, root=out)
    if res["status"] != "ok":
        print(res, file=sys.stderr)
        return 1
    info = res["info"]
    gz = [v["gzip_bytes"] for v in info["rounds"].values()]
    raw = [v["json_bytes"] for v in info["rounds"].values()]
    print(f"{data['meta']['map']}: {len(data['rounds'])} rounds")
    print(f"base parse {t_parse:.1f}s, tick analytics +{res['seconds']:.1f}s ({100 * res['seconds'] / t_parse:.0f}%)")
    print(f"replay {info['replay_hz']} Hz per round: json avg {sum(raw) / len(raw) / 1024:.0f} KiB (max {max(raw) / 1024:.0f}), "
          f"gzip avg {sum(gz) / len(gz) / 1024:.0f} KiB (max {max(gz) / 1024:.0f})")  # fmt: skip
    print(f"ticks file {info.get('ticks_bytes', 0) / 1e6:.1f} MB, events {info['events_bytes'] / 1e3:.0f} kB -> {out}/analytics/0")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m csdemo.analytics")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backfill", help="produce tick artifacts for parsed matches from demos that still exist")
    b.add_argument("--demo-dir", help="directory searched (recursively) for demos matching stored SHA-256")
    b.add_argument("--match-id", type=int)
    b.add_argument("--demo", help="demo file for --match-id")
    b.add_argument("--force", action="store_true", help="also redo matches that already have analytics; skip map check")
    b.set_defaults(fn=cmd_backfill)
    r = sub.add_parser("recompute", help="recompute metrics + replays from stored tick files")
    r.add_argument("--match-id", type=int)
    r.set_defaults(fn=cmd_recompute)
    i = sub.add_parser("inspect", help="run extraction on a demo file, print timings and sizes")
    i.add_argument("demo")
    i.add_argument("--out")
    i.set_defaults(fn=cmd_inspect)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
