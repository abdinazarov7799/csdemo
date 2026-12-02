"""Render jobs: segments -> segment clips (recorded by the phase-2 pipeline) -> composed MP4.

Sync SQLAlchemy, shared by the API router and the parse worker.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from csdemo.api.config import get_settings
from csdemo.api.models import Kill, Match, MatchPlayer, Round, utcnow
from csdemo.api.models_clips import CLIP_ACTIVE, Clip
from csdemo.api.models_montage import SEGMENT_KIND, ClipOption, MusicTrack, RenderJob, RenderSegment
from csdemo.clips.service import clip_dict, clip_file_path, iso

from .compose import ComposeError, MusicMix, compose
from .schemas import Effects, JobIn, KillRef, SegmentIn

log = logging.getLogger("csdemo.montage")

MAX_SEGMENT_S = 300  # a full round with overtime pauses stays below this
MAX_TOTAL_S = 15 * 60
# Victim POV around a kill (switch inside the segment / separate replay segment), seconds.
SWITCH_BEFORE_S, SWITCH_AFTER_S = 2.0, 0.3
REPLAY_BEFORE_S, REPLAY_AFTER_S = 3.0, 0.6
MERGE_GAP_S = 1.0
# Full round: from shortly before the freeze time ends to shortly after the round is decided.
ROUND_LEAD_S, ROUND_TAIL_S = 2.0, 3.0


class JobError(ValueError):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


# --------------------------------------------------------------------------- options


def recorder_options(effects: Effects, *, kills: list[KillRef], tickrate: float, framing: str,
                     start_tick: int, end_tick: int, steamid: str) -> dict:  # fmt: skip
    """What the recorder receives for one clip (recorder/csdemo_recorder/effects.py ClipEffects.from_api)."""
    opts: dict = {
        "hud": effects.hud,
        "xray": effects.xray,
        "highlight_kills": effects.highlight_kills,
        "voice": effects.voice,
        "slowmo": effects.slowmo,
        "speed": effects.speed if effects.slowmo != "off" else 1.0,
        "kill_ticks": sorted(k.tick for k in kills),
        "framing": framing,
        "killfeed_overlay": True,
        "pov_switches": [],
    }
    if effects.enemy_pov == "switch":
        for k in sorted(kills, key=lambda k: k.tick):
            if not k.victim_steamid or k.victim_steamid == steamid:
                continue
            a = max(start_tick + 1, k.tick - int(SWITCH_BEFORE_S * tickrate))
            b = min(end_tick - 1, k.tick + int(SWITCH_AFTER_S * tickrate))
            if b - a > 2:
                # no name: the recorder spectates by slot only (names are console input)
                opts["pov_switches"].append({"from_tick": a, "to_tick": b, "steamid": k.victim_steamid, "slot": None})
    return opts


def _same_look(a: SegmentIn, b: SegmentIn) -> bool:
    return a.match_id == b.match_id and a.steamid == b.steamid and a.effects == b.effects


def merge_overlaps(segs: list[SegmentIn], tickrate_of: dict[int, float]) -> list[SegmentIn]:
    """Join consecutive segments of the same player/match/effects that overlap or almost touch.

    Several kills of one round picked one by one would otherwise repeat footage.
    """
    out: list[SegmentIn] = []
    for s in segs:
        if out and _same_look(out[-1], s):
            prev = out[-1]
            gap = MERGE_GAP_S * tickrate_of.get(s.match_id, 64)
            if prev.start_tick <= s.start_tick <= prev.end_tick + gap:
                out[-1] = prev.model_copy(update={
                    "end_tick": max(prev.end_tick, s.end_tick),
                    "kills": [*prev.kills, *s.kills],
                    "label": prev.label if prev.label == s.label else (prev.label or s.label),
                })  # fmt: skip
                continue
        out.append(s)
    return out


def expand_replays(segs: list[SegmentIn], tickrate_of: dict[int, float]) -> list[SegmentIn]:
    """enemy_pov=replay: after the segment, the same kill again from the victim's eyes."""
    out: list[SegmentIn] = []
    for s in segs:
        out.append(s)
        if s.effects.enemy_pov != "replay":
            continue
        tr = tickrate_of.get(s.match_id, 64)
        for k in sorted(s.kills, key=lambda k: k.tick):
            if not k.victim_steamid or k.victim_steamid == s.steamid:
                continue
            eff = s.effects.model_copy(update={"enemy_pov": "off", "highlight_kills": False})
            out.append(SegmentIn(
                match_id=s.match_id, steamid=k.victim_steamid, round=s.round,
                start_tick=max(0, k.tick - int(REPLAY_BEFORE_S * tr)), end_tick=k.tick + int(REPLAY_AFTER_S * tr),
                label=f"replay: {k.victim_name or k.victim_steamid}", kills=[k], effects=eff,
            ))  # fmt: skip
    return out


# --------------------------------------------------------------------------- create


def _round_of(rounds: list[Round], tick: int) -> int:
    best = 0
    for r in rounds:
        if r.start_tick <= tick:
            best = r.number
    return best


def resolve_kills(s: Session, segs: list[SegmentIn]) -> list[SegmentIn]:
    """Replace every client-sent kill with the Kill row it names (H1: kill metadata reaches the recorder).

    By ``kill_id`` (the kill must belong to the segment's match), else by tick:
    the segment player's kill at that tick. Unknown kills are rejected.
    """
    out = []
    for seg in segs:
        kills: list[KillRef] = []
        for ref in seg.kills:
            if ref.kill_id is not None:
                row = s.get(Kill, ref.kill_id)
                if row is None or row.match_id != seg.match_id:
                    raise JobError(400, f"kill {ref.kill_id} is not a kill of match {seg.match_id}")
            elif ref.tick is not None:
                row = s.scalars(select(Kill).where(Kill.match_id == seg.match_id, Kill.tick == ref.tick,
                                                   Kill.attacker_steamid == seg.steamid).order_by(Kill.id)).first()  # fmt: skip
                if row is None:
                    raise JobError(400, f"no kill of {seg.steamid} at tick {ref.tick} in match {seg.match_id}")
            else:
                raise JobError(400, "a kill needs kill_id or tick")
            kills.append(KillRef(kill_id=row.id, tick=row.tick, victim_steamid=row.victim_steamid,
                                 victim_name=row.victim_name))  # fmt: skip
        out.append(seg.model_copy(update={"kills": kills}))
    return out


def create_job(s: Session, body: JobIn, user_steamid: str | None) -> RenderJob:
    from csdemo.archive import lock_archive

    match_ids = sorted({seg.match_id for seg in body.segments})
    matches = {m.id: m for m in s.scalars(select(Match).where(Match.id.in_(match_ids))).all()}
    for mid in match_ids:
        m = matches.get(mid)
        if m is None:
            raise JobError(404, f"match {mid} not found")
        if m.status != "parsed":
            raise JobError(409, f"match {mid} is not parsed")
        if lock_archive(s, mid) is None:  # locked until commit (retention cleanup race)
            raise JobError(409, f"the demo of match {mid} is not archived any more, it cannot be recorded")
    tickrate_of = {mid: float(matches[mid].tickrate or 64) for mid in match_ids}
    players = {
        (p.match_id, p.steamid): p.name
        for p in s.scalars(select(MatchPlayer).where(MatchPlayer.match_id.in_(match_ids))).all()
    }
    rounds: dict[int, list[Round]] = {}
    for r in s.scalars(select(Round).where(Round.match_id.in_(match_ids)).order_by(Round.number)).all():
        rounds.setdefault(r.match_id, []).append(r)

    for seg in body.segments:
        if (seg.match_id, seg.steamid) not in players:
            raise JobError(400, f"player {seg.steamid} did not play in match {seg.match_id}")
        if seg.end_tick <= seg.start_tick:
            raise JobError(400, "end_tick must be after start_tick")
        if (seg.end_tick - seg.start_tick) / tickrate_of[seg.match_id] > MAX_SEGMENT_S:
            raise JobError(400, f"a segment may be at most {MAX_SEGMENT_S} s long")
        if seg.effects.slowmo == "kill" and not seg.kills:
            raise JobError(400, "slow motion around the kill needs the kill (kills[])")

    segs = resolve_kills(s, list(body.segments))
    if body.merge_overlaps:
        segs = merge_overlaps(segs, tickrate_of)
    segs = expand_replays(segs, tickrate_of)
    if len(segs) > 80:
        raise JobError(400, "too many segments")
    total = 0.0
    for seg in segs:
        d = (seg.end_tick - seg.start_tick) / tickrate_of[seg.match_id]
        if seg.effects.slowmo == "all":
            d /= seg.effects.speed
        total += d
    if total > MAX_TOTAL_S:
        raise JobError(400, f"the montage would be longer than {MAX_TOTAL_S // 60} minutes")

    music = None
    if body.music is not None:
        music = s.get(MusicTrack, body.music.music_id)
        if music is None or (user_steamid and music.owner != user_steamid):
            raise JobError(404, "music track not found")

    job = RenderJob(
        kind=body.kind,
        title=(body.title or "").strip()[:128] or _default_title(body.kind, segs, players),
        requested_by=user_steamid,
        status="recording",
        resolution=body.resolution,
        fps=body.fps,
        orientation=body.orientation,
        options=_job_options(body),
    )
    s.add(job)
    s.flush()
    for pos, seg in enumerate(segs):
        name = players.get((seg.match_id, seg.steamid), seg.steamid)
        rnd = seg.round or _round_of(rounds.get(seg.match_id, []), seg.start_tick)
        clip = Clip(
            match_id=seg.match_id, highlight_id=None, round=rnd, kind=SEGMENT_KIND,
            detail=f"job {job.id} #{pos + 1}", steamid=seg.steamid, player_name=name,
            start_tick=seg.start_tick, end_tick=seg.end_tick,
            resolution=body.resolution, fps=body.fps, orientation=body.orientation,
            requested_by=user_steamid, status="queued",
        )  # fmt: skip
        s.add(clip)
        s.flush()
        s.add(ClipOption(clip_id=clip.id, options=recorder_options(
            seg.effects, kills=seg.kills, tickrate=tickrate_of[seg.match_id], framing=body.framing,
            start_tick=seg.start_tick, end_tick=seg.end_tick, steamid=seg.steamid)))  # fmt: skip
        s.add(RenderSegment(
            job_id=job.id, position=pos, match_id=seg.match_id, round=rnd, steamid=seg.steamid, player_name=name,
            start_tick=seg.start_tick, end_tick=seg.end_tick, label=seg.label, clip_id=clip.id,
        ))  # fmt: skip
    s.commit()
    return job


def _job_options(body: JobIn) -> dict:
    o = {
        "transition": body.transition,
        "transition_s": body.transition_s,
        "game_volume": body.game_volume,
        "duck": body.duck,
        "framing": body.framing,
        "music": body.music.model_dump() if body.music else None,
    }
    return o


def _default_title(kind: str, segs: list[SegmentIn], players: dict) -> str:
    names = []
    for seg in segs:
        n = players.get((seg.match_id, seg.steamid))
        if n and n not in names and not (seg.label or "").startswith("replay"):
            names.append(n)
    who = ", ".join(names[:3]) + ("…" if len(names) > 3 else "")
    if kind == "round" and segs:
        return f"Raund {segs[0].round or ''}: {who}".replace("  ", " ")
    return {"montage": "Montaj", "narezka": "Narezka", "round": "Raund"}.get(kind, kind) + (f": {who}" if who else "")


def round_segment(s: Session, match_id: int, round_no: int, steamid: str, effects: Effects) -> SegmentIn:
    """A full round from one player's POV: freeze-time end (minus a lead) to the round end (plus a tail)."""
    m = s.get(Match, match_id)
    if m is None:
        raise JobError(404, "match not found")
    r = s.scalars(select(Round).where(Round.match_id == match_id, Round.number == round_no)).first()
    if r is None:
        raise JobError(404, "round not found")
    tr = float(m.tickrate or 64)
    nxt = s.scalars(select(Round).where(Round.match_id == match_id, Round.number == round_no + 1)).first()
    start = max(r.start_tick, (r.freeze_end_tick or r.start_tick) - int(ROUND_LEAD_S * tr))
    end = r.end_tick + int(ROUND_TAIL_S * tr)
    if nxt is not None:
        end = min(end, nxt.start_tick)
    kills = [
        KillRef(kill_id=k.id, tick=k.tick)
        for k in s.scalars(
            select(Kill).where(Kill.match_id == match_id, Kill.round == round_no, Kill.attacker_steamid == steamid)
            .order_by(Kill.tick)
        ).all()
        if k.victim_steamid != steamid
    ][:10]  # fmt: skip
    if effects.slowmo == "kill" and not kills:
        effects = effects.model_copy(update={"slowmo": "off"})
    return SegmentIn(match_id=match_id, steamid=steamid, round=round_no, start_tick=start, end_tick=end,
                     label=f"Raund {round_no}", kills=kills, effects=effects)  # fmt: skip


# --------------------------------------------------------------------------- slots (victim POV)


def extra_slot_requests(s: Session, clip_ids: list[int]) -> list[tuple[int, str]]:
    """(tick, steamid) pairs besides the POV player that the recorder must spectate (victim POV switches)."""
    out = []
    for o in s.scalars(select(ClipOption).where(ClipOption.clip_id.in_(clip_ids))).all():
        for sw in (o.options or {}).get("pov_switches") or []:
            out.append((int(sw["from_tick"]), str(sw["steamid"])))
    return out


def apply_extra_slots(s: Session, clip_ids: list[int], slots: dict[tuple[int, str], int]) -> None:
    for o in s.scalars(select(ClipOption).where(ClipOption.clip_id.in_(clip_ids))).all():
        opts = dict(o.options or {})
        sws = []
        for sw in opts.get("pov_switches") or []:
            sw = dict(sw)
            sw["slot"] = slots.get((int(sw["from_tick"]), str(sw["steamid"])))
            sws.append(sw)
        if sws:
            opts["pov_switches"] = sws
            o.options = opts  # reassign: JSON columns do not track in-place changes


def options_for(s: Session, clip_ids: list[int]) -> dict[int, dict]:
    return {o.clip_id: o.options for o in s.scalars(select(ClipOption).where(ClipOption.clip_id.in_(clip_ids))).all()}


# --------------------------------------------------------------------------- views


def job_of_clip(s: Session, clip_id: int) -> int | None:
    seg = s.scalars(select(RenderSegment).where(RenderSegment.clip_id == clip_id)).first()
    return seg.job_id if seg else None


def job_dict(s: Session, job: RenderJob, with_segments: bool = True) -> dict:
    segs = s.scalars(select(RenderSegment).where(RenderSegment.job_id == job.id).order_by(RenderSegment.position)).all()
    clips = {c.id: c for c in s.scalars(select(Clip).where(Clip.id.in_([g.clip_id for g in segs if g.clip_id]))).all()}
    maps = {m.id: m.map for m in s.scalars(select(Match).where(Match.id.in_({g.match_id for g in segs}))).all()}
    seg_out, progress, notes = [], [], []
    for g in segs:
        c = clips.get(g.clip_id) if g.clip_id else None
        st = c.status if c else "failed"
        p = 1.0 if st == "done" else (c.progress or 0.0) if c else 0.0
        progress.append(1.0 if st == "failed" else p)
        if c is not None and c.note and st in CLIP_ACTIVE:
            notes.append(c.note)
        seg_out.append({
            "id": g.id, "position": g.position, "match_id": g.match_id, "map": maps.get(g.match_id, ""),
            "round": g.round, "steamid": g.steamid, "player_name": g.player_name,
            "start_tick": g.start_tick, "end_tick": g.end_tick, "label": g.label, "clip_id": g.clip_id,
            "status": st, "progress": round(p, 4), "error": c.error if c else "segment clip deleted",
            "duration_s": c.duration_s if c else None,
        })  # fmt: skip
    rec = sum(progress) / len(progress) if progress else 0.0
    overall = {"recording": 0.9 * rec, "composing": 0.95, "done": 1.0}.get(job.status, rec * 0.9)
    out_clip = s.get(Clip, job.output_clip_id) if job.output_clip_id else None
    d = {
        "id": job.id, "kind": job.kind, "title": job.title, "status": job.status,
        "progress": round(overall, 4), "note": job.note or (notes[0] if notes and job.status == "recording" else None),
        "error": job.error, "requested_by": job.requested_by,
        "resolution": job.resolution, "fps": job.fps, "orientation": job.orientation,
        "options": job.options or {}, "shared": bool(job.shared),
        "segments_total": len(segs), "segments_done": sum(1 for x in seg_out if x["status"] == "done"),
        "segments_failed": sum(1 for x in seg_out if x["status"] == "failed"),
        "duration_s": job.duration_s,
        "output_clip": clip_dict(out_clip, s.get(Match, out_clip.match_id)) if out_clip else None,
        "created_at": iso(job.created_at), "updated_at": iso(job.updated_at), "finished_at": iso(job.finished_at),
    }  # fmt: skip
    if with_segments:
        d["segments"] = seg_out
    return d


# --------------------------------------------------------------------------- compose


def jobs_ready_to_compose(s: Session | None = None) -> list[int]:
    """Jobs still 'recording' whose segment clips are all finished (done or failed)."""
    from csdemo.api.db import get_sessionmaker

    own = s is None
    s = s or get_sessionmaker()()
    try:
        ready = []
        for job in s.scalars(select(RenderJob).where(RenderJob.status == "recording")).all():
            segs = s.scalars(select(RenderSegment).where(RenderSegment.job_id == job.id)).all()
            ids = [g.clip_id for g in segs if g.clip_id]
            active = s.scalars(select(Clip.id).where(Clip.id.in_(ids), Clip.status.in_(CLIP_ACTIVE))).all()
            if not active:
                ready.append(job.id)
        return ready
    finally:
        if own:
            s.close()


def compose_job(job_id: int) -> int | None:
    """Compose a job whose segments are all finished. Returns the new output clip id (to notify), else None.

    Safe to call any number of times: only the call that moves the job from
    'recording' to 'composing' does the work.
    """
    from csdemo.api.db import get_sessionmaker

    settings = get_settings()
    Session_ = get_sessionmaker()
    with Session_() as s:
        job = s.get(RenderJob, job_id)
        if job is None or job.status != "recording":
            return None
        segs = s.scalars(select(RenderSegment).where(RenderSegment.job_id == job_id).order_by(RenderSegment.position)).all()
        clips = {c.id: c for c in s.scalars(select(Clip).where(Clip.id.in_([g.clip_id for g in segs if g.clip_id]))).all()}
        if any(c.status in CLIP_ACTIVE for c in clips.values()):
            return None
        claimed = s.execute(
            update(RenderJob).where(RenderJob.id == job_id, RenderJob.status == "recording")
            .values(status="composing", updated_at=utcnow(), note=None)
        ).rowcount  # fmt: skip
        s.commit()
        if not claimed:
            return None
        files, failed = [], []
        for g in segs:
            c = clips.get(g.clip_id) if g.clip_id else None
            p = clip_file_path(c) if c is not None and c.status == "done" else None
            if p is not None and p.is_file():
                files.append(p)
            else:
                failed.append(f"#{g.position + 1}: {(c.error if c else 'deleted') or 'failed'}")
        opts = dict(job.options or {})
        music_opts = opts.get("music")
        music = None
        if music_opts:
            t = s.get(MusicTrack, music_opts["music_id"])
            if t is not None and (settings.music_dir / t.file_name).is_file():
                music = MusicMix(settings.music_dir / t.file_name, float(music_opts.get("offset_s", 0)),
                                 float(music_opts.get("volume", 0.8)), float(music_opts.get("fade_in_s", 1)),
                                 float(music_opts.get("fade_out_s", 2)))  # fmt: skip
        first = segs[0] if segs else None
        from csdemo.api.models_clips import RESOLUTIONS

        w, h = RESOLUTIONS.get(job.resolution, RESOLUTIONS["1080p"])
        if job.orientation == "vertical":
            w, h = h, h * 16 // 9 - (h * 16 // 9) % 2
        spec = dict(kind=job.kind, title=job.title, requested_by=job.requested_by, resolution=job.resolution,
                    fps=job.fps, orientation=job.orientation)  # fmt: skip

    def fail(msg: str) -> None:
        with Session_() as s2:
            j = s2.get(RenderJob, job_id)
            if j is not None:
                j.status, j.error, j.finished_at = "failed", msg[:4000], utcnow()
                s2.commit()
        log.error("job %s failed: %s", job_id, msg)

    if not files:
        fail("no segment was recorded: " + "; ".join(failed)[:3000])
        return None
    out = settings.clips_dir / f"montage_{job_id}_{int(time.time())}.mp4"
    try:
        info = compose(
            files, out, ffmpeg=settings.ffmpeg_bin, ffprobe=settings.ffprobe_bin, width=w, height=h, fps=spec["fps"],
            transition=opts.get("transition", "crossfade"), transition_s=float(opts.get("transition_s", 0.5)),
            game_volume=float(opts.get("game_volume", 1.0)), duck=bool(opts.get("duck")), music=music,
            x264_preset=settings.montage_x264_preset, crf=settings.montage_crf,
        )  # fmt: skip
    except (ComposeError, OSError, ValueError) as e:
        fail(f"composition failed: {e}")
        return None
    except Exception as e:  # noqa: BLE001 - never leave a job in "composing"
        fail(f"composition failed: {e!r}")
        return None

    with Session_() as s:
        job = s.get(RenderJob, job_id)
        if job is None:  # deleted while composing
            out.unlink(missing_ok=True)
            return None
        clip = Clip(
            match_id=first.match_id, highlight_id=None, round=first.round, kind=spec["kind"],
            detail=spec["title"][:64], steamid=first.steamid, player_name=first.player_name,
            start_tick=first.start_tick, end_tick=first.end_tick, resolution=spec["resolution"], fps=spec["fps"],
            orientation=spec["orientation"], requested_by=spec["requested_by"], status="done", prepared=True,
            progress=1.0, file_name=out.name, file_size=out.stat().st_size, duration_s=info["duration_s"],
            width=info["width"], height=info["height"], encoder="libx264", started_at=job.created_at,
            finished_at=utcnow(), note=(f"{len(failed)} segment(s) failed and were skipped" if failed else None),
        )  # fmt: skip
        s.add(clip)
        s.flush()
        job.status, job.output_clip_id, job.duration_s = "done", clip.id, info["duration_s"]
        job.finished_at = utcnow()
        job.note = clip.note
        job.error = None
        s.commit()
        log.info("job %s composed: %s (%.1fs, %sx%s)", job_id, out.name, info["duration_s"] or 0, info["width"], info["height"])
        return clip.id


def recompose(s: Session, job: RenderJob, changes: dict) -> None:
    """Change music/transition options of a finished job and compose it again (no new recording)."""
    if job.status not in ("done", "failed"):
        raise JobError(409, "the job is still running")
    segs = s.scalars(select(RenderSegment).where(RenderSegment.job_id == job.id)).all()
    clips = s.scalars(select(Clip).where(Clip.id.in_([g.clip_id for g in segs if g.clip_id]))).all()
    if not any(c.status == "done" and (p := clip_file_path(c)) is not None and p.is_file() for c in clips):
        raise JobError(409, "no recorded segment is left to compose")
    opts = dict(job.options or {})
    opts.update(changes)
    job.options = opts
    job.status, job.error, job.note = "recording", None, None
    s.commit()


def delete_job(s: Session, job: RenderJob) -> None:
    segs = s.scalars(select(RenderSegment).where(RenderSegment.job_id == job.id)).all()
    clips = s.scalars(select(Clip).where(Clip.id.in_([g.clip_id for g in segs if g.clip_id]))).all()
    if job.status == "composing" or any(c.status in ("recording", "encoding") for c in clips):
        raise JobError(409, "the job is being recorded right now")
    paths = [clip_file_path(c) for c in clips]
    for o in s.scalars(select(ClipOption).where(ClipOption.clip_id.in_([c.id for c in clips]))).all():
        s.delete(o)
    for c in clips:
        s.delete(c)
    for g in segs:
        s.delete(g)
    s.delete(job)
    s.commit()
    for p in paths:
        if p is not None:
            Path(p).unlink(missing_ok=True)
