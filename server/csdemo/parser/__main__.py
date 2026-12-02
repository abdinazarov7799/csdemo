"""CLI: python -m csdemo.parser path/to/demo.dem [--json out.json] [--stats]

Accepts compressed demos too (.gz / .zst / .bz2).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from csdemo.decompress import decompress_to

from .core import parse_demo


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m csdemo.parser")
    ap.add_argument("demo", type=Path)
    ap.add_argument("--json", dest="json_out", type=Path, help="write parsed dict to this file")
    ap.add_argument("--stats", action="store_true", help="also compute stats + highlights")
    args = ap.parse_args(argv)

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        dem = decompress_to(args.demo, Path(td) / "demo.dem")
        data = parse_demo(str(dem))
    if args.stats:
        from csdemo.highlights import detect_highlights
        from csdemo.stats import compute_player_stats

        data["player_stats"] = compute_player_stats(data)
        data["highlights"] = detect_highlights(data)
    elapsed = time.monotonic() - t0

    if args.json_out:
        args.json_out.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    t1, t2 = data["teams"]
    print(
        f"{data['meta']['map']}: {t1['name']} {t1['score']} - {t2['score']} {t2['name']} | "
        f"{len(data['rounds'])} rounds, {len(data['kills'])} deaths, {len(data['players'])} players "
        f"({elapsed:.1f}s)",
        file=sys.stderr,
    )
    if args.stats:
        for p in sorted(data["player_stats"], key=lambda p: (p["team"], -p["rating"])):
            print(
                f"  {p['team']} {p['name'][:18]:18} K{p['kills']:3} D{p['deaths']:3} A{p['assists']:3} "
                f"ADR {p['adr']:6.1f} HS {p['hs_pct']:5.1f}% KAST {p['kast_pct']:5.1f}% "
                f"rating {p['rating']:.2f} clutch {p['clutches_won']}/{p['clutches_attempted']}",
                file=sys.stderr,
            )
        for h in data["highlights"]:
            print(f"  R{h['round']:2} {h['kind']:12} {h['player_name']} {h['detail'] or ''}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
