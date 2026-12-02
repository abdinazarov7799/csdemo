"""CS2 radar (overview) transforms.

``map_data.json`` holds, per map, the values of the game's own overview file
``resource/overviews/<map>.txt`` (``pos_x``, ``pos_y``, ``scale`` and, for
multi-level maps, the altitude that separates the lower radar image).  Values
were taken from the CS2 game depot as mirrored by SteamDatabase/GameTracking-CS2
and cross-checked against MurkyYT/cs2-map-icons (identical for every map).

World -> radar pixel (radar images are 1024x1024)::

    px = (x - pos_x) / scale
    py = (pos_y - y) / scale

The radar images themselves are Valve's property and are not stored in this
repository; ``python -m csdemo.maps fetch`` downloads them at setup time (see
server/docs/radars.md).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).with_name("map_data.json")
RADAR_SIZE = 1024
# Active-duty / Premier pool plus common maps; fetch defaults to these.
DEFAULT_POOL = (
    "de_ancient", "de_anubis", "de_dust2", "de_inferno", "de_mirage", "de_nuke",
    "de_overpass", "de_train", "de_vertigo", "de_cache", "cs_italy", "cs_office",
)  # fmt: skip


@lru_cache
def all_maps() -> dict[str, dict]:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))["maps"]


def map_info(name: str | None) -> dict | None:
    if not name:
        return None
    return all_maps().get(name)


def world_to_radar(name: str, x: float, y: float) -> tuple[float, float] | None:
    m = map_info(name)
    if m is None:
        return None
    return (x - m["pos_x"]) / m["scale"], (m["pos_y"] - y) / m["scale"]


def is_lower(name: str, z: float) -> bool:
    m = map_info(name)
    if not m or m.get("lower_max_z") is None:
        return False
    return z < m["lower_max_z"]
