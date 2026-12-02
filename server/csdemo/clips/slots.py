"""Player slots for ``spec_player`` in CS2 demo playback.

CS2's ``spec_player <n>`` takes the player slot, which in demos is the
controller's user id + 1 (CS Demo Manager: src/node/database/match/
fetch-match-players-slots.ts, "The player slot is the user id + 1 in demos";
clipforge passes the same 1..N slot). Names are unreliable (unicode, spaces,
duplicates), so slots are resolved from the demo itself with demoparser2 at the
clip's start tick.
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterable
from pathlib import Path

from csdemo.decompress import decompress_to


def resolve_slots(demo: Path, wanted: Iterable[tuple[int, str]], max_bytes: int | None = None) -> dict[tuple[int, str], int]:
    """Return {(tick, steamid): slot} for every resolvable (tick, steamid) pair."""
    from demoparser2 import DemoParser

    wanted = list(wanted)
    if not wanted:
        return {}
    ticks = sorted({t for t, _ in wanted})
    with tempfile.TemporaryDirectory(prefix="csdemo-slots-") as td:
        plain = Path(td) / "d.dem"
        decompress_to(Path(demo), plain, max_bytes=max_bytes)
        df = DemoParser(str(plain)).parse_ticks(["user_id"], ticks=ticks)
    rows = df[["tick", "steamid", "user_id"]].to_dict("records") if len(df) else []
    by_steam: dict[str, list[tuple[int, int]]] = {}
    for r in rows:
        if r["user_id"] is None or r["steamid"] is None:
            continue
        by_steam.setdefault(str(r["steamid"]), []).append((int(r["tick"]), int(r["user_id"])))
    out = {}
    for tick, steamid in wanted:
        cands = by_steam.get(str(steamid))
        if not cands:
            continue
        # exact tick, else the nearest sampled one (a player may be missing on a tick)
        _, uid = min(cands, key=lambda c: abs(c[0] - tick))
        out[(tick, steamid)] = uid + 1
    return out
