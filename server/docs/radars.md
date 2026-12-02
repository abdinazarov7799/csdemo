# Radar images and coordinates

## Coordinates (committed)

`csdemo/maps/map_data.json` holds the overview transform of each map —
`pos_x`, `pos_y`, `scale` and, for multi-level maps, `lower_max_z` — copied from
the game's own `resource/overviews/<map>.txt` (CS2 depot, mirrored by
SteamDatabase/GameTracking-CS2; cross-checked against MurkyYT/cs2-map-icons
`data/available.json`, identical for every map; fetched 2026-12-02).

    radar_px = (x - pos_x) / scale
    radar_py = (pos_y - y) / scale          # radar images are 1024x1024

Multi-level maps (`verticalsections` in the overview file): de_nuke
(lower < −495), de_vertigo (lower < 11700), de_train (lower < −50). Points with
`z < lower_max_z` belong to `<map>_lower_radar_psd.png`, which uses the same
transform. The replay picks the level of the followed player (or of most living
players) and dims players on the other level; the heatmap has a level selector.

If Valve changes a map, re-check the overview file and update the JSON.

## Images (NOT committed)

Radar PNGs are Valve's property, so they are not stored in the repository. Get
them once at setup:

    # inside the api container (or a venv with server/ on the path)
    docker compose exec api python -m csdemo.maps fetch          # premier pool + cache/italy/office
    docker compose exec api python -m csdemo.maps fetch --all    # every map in map_data.json
    docker compose exec api python -m csdemo.maps list

This downloads `<map>_radar_psd.png` (and `_lower_` variants) from
MurkyYT/cs2-map-icons (images extracted from the official depot on every CS2
update; the repo states the assets are Valve's) into
`$CSDEMO_DATA_DIR/radars/`, served at `/api/maps/<map>/radar[?level=lower]`.
Use `--base-url` to pin a release tag (e.g. `.../manifest-<id>/images/radars`).

Alternative without third parties — extract from your own CS2 install with
Source 2 Viewer (ValveResourceFormat) CLI on Windows:

    Source2Viewer-CLI.exe -i "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk" ^
        --vpk_filepath panorama/images/overheadmaps -o C:\radars -d
    python -m csdemo.maps fetch --from-dir C:\radars\panorama\images\overheadmaps

(CLI flags as of Source 2 Viewer 10.x; check `Source2Viewer-CLI.exe --help` if they changed.)

Without images the replay and heatmap still work on a dark grid background.
