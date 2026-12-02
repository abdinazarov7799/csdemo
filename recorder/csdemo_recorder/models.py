from __future__ import annotations

from dataclasses import dataclass, field

from .effects import ClipEffects


@dataclass(frozen=True)
class ClipSpec:
    id: int
    start_tick: int
    end_tick: int
    steamid: str
    player_name: str
    spec_slot: int | None = None
    orientation: str = "horizontal"
    round: int = 0
    kind: str = ""
    # Phase 5 effects (None: an older server, phase-2 behaviour)
    effects: ClipEffects | None = None

    def duration_s(self, tickrate: float) -> float:
        return max(self.end_tick - self.start_tick, 0) / tickrate


@dataclass(frozen=True)
class Batch:
    """One CS2 run: clips of one demo with the same resolution and fps (from /recorder/claim)."""

    match_id: int
    map: str
    tickrate: int
    width: int
    height: int
    fps: int
    resolution: str
    demo_url: str
    demo_sha256: str | None
    demo_size: int
    clips: tuple[ClipSpec, ...] = field(default_factory=tuple)

    @classmethod
    def from_api(cls, d: dict) -> Batch:
        clips = tuple(
            ClipSpec(
                id=c["id"],
                start_tick=int(c["start_tick"]),
                end_tick=int(c["end_tick"]),
                steamid=str(c["steamid"]),
                player_name=c.get("player_name") or "",
                spec_slot=c.get("spec_slot"),
                orientation=c.get("orientation") or "horizontal",
                round=c.get("round") or 0,
                kind=c.get("kind") or "",
                effects=ClipEffects.from_api(c.get("options")),
            )
            for c in d["clips"]
        )
        return cls(
            match_id=d["match_id"],
            map=d.get("map") or "",
            tickrate=int(d.get("tickrate") or 64),
            width=int(d["width"]),
            height=int(d["height"]),
            fps=int(d["fps"]),
            resolution=d.get("resolution") or f"{d['height']}p",
            demo_url=d["demo"]["url"],
            demo_sha256=d["demo"].get("sha256"),
            demo_size=int(d["demo"].get("size") or 0),
            clips=tuple(sorted(clips, key=lambda c: (c.start_tick, c.id))),
        )

    def total_seconds(self) -> float:
        """Game seconds to record, weighted by frames per game second (slow motion records more frames)."""
        from .effects import rec_fps

        return sum(c.duration_s(self.tickrate) * rec_fps(self.fps, c.effects) / self.fps for c in self.clips)


@dataclass
class ClipResult:
    clip_id: int
    ok: bool
    path: str | None = None  # final MP4
    error: str | None = None
    retryable: bool = False  # True: give the clip back to the queue
