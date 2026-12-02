"""Glue between the upload pipeline and tick analytics.

``build_analytics`` runs while the demo still exists (the ingest pipeline
deletes it right after), writes the on-disk artifacts and returns the metrics;
``store_analytics`` puts the metrics into the DB.  Neither ever raises: a
failure here must not fail the match itself.
"""

from __future__ import annotations

import logging
import time
import traceback
from pathlib import Path

from sqlalchemy import delete

from .extract import TickData, extract_ticks
from .metrics import METRICS_VERSION, compute_match_metrics
from .replay import build_replays
from .store import get_analytics_settings, load_json_zst, load_ticks, match_dir, write_artifacts

log = logging.getLogger("csdemo.analytics")


def _produce(td: TickData, data: dict, match_id: int, root: Path | None, events: dict | None = None) -> dict:
    s = get_analytics_settings()
    hz = s.replay_hz if s.replay_hz in (4, 8, 16, 32) else 8
    events = events if events is not None else td.events
    metrics = compute_match_metrics(data, td, events)
    replays = build_replays(td, data, events, hz=hz, economy=metrics["economy"])
    info = write_artifacts(
        match_id, td, {**events, "economy": metrics["economy"]}, replays, root=root,
        keep_full_ticks=s.keep_full_ticks, replay_hz=hz,
    )  # fmt: skip
    return {"metrics": metrics, "info": info, "replay_hz": hz}


def build_analytics(demo_path: str, data: dict, match_id: int, root: Path | None = None) -> dict:
    """Extract ticks from the demo, write artifacts, compute metrics.

    Returns {"status": "ok", "metrics", "info", "seconds"} or {"status": "failed", "error"}
    (or {"status": "disabled"}).
    """
    if not get_analytics_settings().tick_analytics:
        return {"status": "disabled"}
    t0 = time.monotonic()
    try:
        td = extract_ticks(demo_path, data)
        res = _produce(td, data, match_id, root)
        res["status"] = "ok"
        res["seconds"] = round(time.monotonic() - t0, 2)
        log.info("match %s: tick analytics in %.1fs", match_id, res["seconds"])
        return res
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # noqa: BLE001 - demoparser2 panics raise pyo3 PanicException (BaseException)
        log.error("match %s: tick analytics failed: %s", match_id, e)
        log.debug("%s", traceback.format_exc())
        return {"status": "failed", "error": f"{type(e).__name__}: {e}"[:2000], "seconds": round(time.monotonic() - t0, 2)}


def recompute_from_artifacts(data: dict, match_id: int, root: Path | None = None) -> dict:
    """Recompute metrics + replays from the stored full-rate tick file (no demo needed)."""
    d = match_dir(match_id, root)
    tick_file = d / "ticks.npz.zst"
    if not tick_file.exists():
        return {"status": "failed", "error": "no stored tick data (CSDEMO_KEEP_FULL_TICKS was off?)"}
    t0 = time.monotonic()
    try:
        td = load_ticks(tick_file)
        events = load_json_zst(d / "events.json.zst")
        events.pop("economy", None)
        res = _produce(td, data, match_id, root, events=events)
        res["status"] = "ok"
        res["seconds"] = round(time.monotonic() - t0, 2)
        return res
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # noqa: BLE001
        log.exception("match %s: recompute failed", match_id)
        return {"status": "failed", "error": f"{type(e).__name__}: {e}"[:2000]}


def store_analytics(session, match_id: int, res: dict) -> None:
    """Replace the match's analytics rows with ``res`` (from build_analytics)."""
    from csdemo.api.models_analytics import MatchAnalytics, PlayerMatchMetrics

    if res.get("status") == "disabled":
        return
    session.execute(delete(PlayerMatchMetrics).where(PlayerMatchMetrics.match_id == match_id))
    session.execute(delete(MatchAnalytics).where(MatchAnalytics.match_id == match_id))
    if res.get("status") != "ok":
        session.add(MatchAnalytics(match_id=match_id, status="failed", error=res.get("error"), seconds=res.get("seconds")))
        return
    metrics = res["metrics"]
    session.add(
        MatchAnalytics(
            match_id=match_id,
            status="ok",
            metrics_version=METRICS_VERSION,
            replay_hz=res.get("replay_hz"),
            seconds=res.get("seconds"),
            info=res.get("info"),
            economy={str(k): v for k, v in metrics["economy"].items()},
        )
    )
    for sid, m in metrics["players"].items():
        session.add(PlayerMatchMetrics(match_id=match_id, steamid=sid, version=METRICS_VERSION, data=m))
