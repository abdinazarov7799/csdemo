import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getReplayIndex, getReplayRound, type MapInfo, type ReplayRound } from "../../api/analytics";
import type { Highlight, MatchDetail } from "../../api/types";
import { formatClock, kindLabel, weaponLabel } from "../../lib/format";
import { BUY_LABEL } from "../../lib/metrics";
import { RADAR, SIDE_COLOR, drawRadarBackground, isLower, toRadar, useImage, useWidth } from "../../lib/radar";
import { ErrorState, Loading } from "../States";

const SPEEDS = [0.5, 1, 2, 4];
const ROUND_TIME_S = 115; // CS2 competitive round time 1:55
const BOMB_TIME_S = 40;
const SMOKE_RADIUS = 144; // world units
const FIRE_RADIUS = 120;
const KILL_LINE_S = 1.6;

interface View {
  size: number; // css px of the square canvas
  zoom: number;
  cx: number; // radar-space centre (0..1024)
  cy: number;
}

type Level = "auto" | "upper" | "lower";

function lerp(a: number, b: number, t: number) {
  return a + (b - a) * t;
}
function lerpAngle(a: number, b: number, t: number) {
  let d = ((b - a + 540) % 360) - 180;
  if (d < -180) d += 360;
  return a + d * t;
}

interface PlayerState {
  i: number;
  x: number;
  y: number;
  z: number;
  yaw: number;
  hp: number;
  armor: number;
  w: number;
  alive: boolean;
  kit: boolean;
  helmet: boolean;
}

function stateAt(r: ReplayRound, tick: number): PlayerState[] {
  const f = Math.max(0, Math.min(r.n - 1, (tick - r.t0) / r.step));
  const i0 = Math.floor(f);
  const i1 = Math.min(r.n - 1, i0 + 1);
  const a = f - i0;
  const F = r.frames;
  return r.players.map((_, p) => {
    const alive0 = (F.flags[p][i0] & 1) === 1;
    const alive1 = (F.flags[p][i1] & 1) === 1;
    const k = alive0 && alive1 ? a : 0;
    return {
      i: p,
      x: lerp(F.x[p][i0], F.x[p][i1], k),
      y: lerp(F.y[p][i0], F.y[p][i1], k),
      z: lerp(F.z[p][i0], F.z[p][i1], k),
      yaw: lerpAngle(F.yaw[p][i0], F.yaw[p][i1], k),
      hp: F.hp[p][a < 0.5 ? i0 : i1],
      armor: F.armor[p][i0],
      w: F.w[p][i0],
      alive: a < 0.5 ? alive0 : alive1,
      kit: (F.flags[p][i0] & 2) === 2,
      helmet: (F.flags[p][i0] & 4) === 4,
    };
  });
}

function bombState(r: ReplayRound, tick: number) {
  let last: ReplayRound["bomb"][number] | null = null;
  let planted: ReplayRound["bomb"][number] | null = null;
  let carrier = -1;
  for (const b of r.bomb) {
    if (b.tick > tick) break;
    if (["pickup", "dropped", "planted", "defused", "exploded"].includes(b.type)) last = b;
    if (b.type === "planted") planted = b;
    if (b.type === "pickup") carrier = b.p;
    if (b.type === "dropped" || b.type === "planted") carrier = -1;
  }
  return { last, planted, carrier };
}

function draw(
  ctx: CanvasRenderingContext2D,
  r: ReplayRound,
  map: MapInfo,
  tick: number,
  view: View,
  imgs: { upper: HTMLImageElement | null; lower: HTMLImageElement | null },
  level: "upper" | "lower",
  follow: number,
  dpr: number,
) {
  const { size, zoom } = view;
  const k = (size / RADAR) * zoom;
  const ox = size / 2 - view.cx * k;
  const oy = size / 2 - view.cy * k;
  const P = (x: number, y: number): [number, number] => {
    const [rx, ry] = toRadar(map, x, y);
    return [ox + rx * k, oy + ry * k];
  };
  const U = (units: number) => (units / map.scale) * k; // world units -> css px
  const multi = map.lower_max_z !== null;
  const onLevel = (z: number) => !multi || (isLower(map, z) ? "lower" : "upper") === level;

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#0d1117";
  ctx.fillRect(0, 0, size, size);
  ctx.save();
  ctx.translate(ox, oy);
  ctx.scale(k, k);
  drawRadarBackground(ctx, level === "lower" ? imgs.lower ?? imgs.upper : imgs.upper, RADAR);
  ctx.restore();

  const tr = r.tickrate;
  const sideOf = (p: number) => r.players[p]?.side ?? "CT";

  // ---- grenades
  for (const g of r.grenades) {
    if (tick < g.throw_tick) continue;
    const thrower = g.p >= 0 ? sideOf(g.p) : "CT";
    if (tick < g.det_tick && g.path.length > 1) {
      // in flight: trail + projectile
      ctx.strokeStyle = "rgba(255,255,255,0.35)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      let px = 0,
        py = 0;
      for (let q = 0; q < g.path.length; q++) {
        const [t, x, y] = g.path[q];
        if (t > tick) {
          const [t0, x0, y0] = g.path[q - 1] ?? g.path[q];
          const a = t === t0 ? 0 : (tick - t0) / (t - t0);
          [px, py] = P(lerp(x0, x, a), lerp(y0, y, a));
          ctx.lineTo(px, py);
          break;
        }
        [px, py] = P(x, y);
        if (q === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.fillStyle = g.type === "flash" ? "#fff" : g.type === "he" ? "#ff6b6b" : g.type === "smoke" ? "#c9d1d9" : g.type === "molotov" ? "#ff9f43" : "#999";
      ctx.beginPath();
      ctx.arc(px, py, 3, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }
    if (!g.pos) continue;
    const [gx, gy] = P(g.pos[0], g.pos[1]);
    const since = (tick - g.det_tick) / tr;
    if (g.type === "smoke") {
      const end = g.end_tick ?? g.det_tick + 18 * tr;
      if (tick > end) continue;
      const fade = Math.min(1, (end - tick) / tr, since * 2 + 0.2);
      ctx.fillStyle = `rgba(200,206,214,${0.55 * fade})`;
      ctx.strokeStyle = `rgba(${thrower === "CT" ? "95,168,232" : "230,162,60"},${0.7 * fade})`;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(gx, gy, U(SMOKE_RADIUS) * Math.min(1, since * 2 + 0.3), 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    } else if (g.type === "molotov") {
      const end = g.end_tick ?? g.det_tick + 7 * tr;
      if (tick > end) continue;
      ctx.fillStyle = "rgba(255,110,40,0.42)";
      ctx.strokeStyle = "rgba(255,160,60,0.8)";
      ctx.beginPath();
      ctx.arc(gx, gy, U(FIRE_RADIUS), 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    } else if (g.type === "flash" || g.type === "he") {
      if (since > 0.6) continue;
      const a = 1 - since / 0.6;
      ctx.fillStyle = g.type === "flash" ? `rgba(255,255,255,${0.8 * a})` : `rgba(255,80,60,${0.6 * a})`;
      ctx.beginPath();
      ctx.arc(gx, gy, U(g.type === "flash" ? 90 : 160) * (0.4 + since), 0, Math.PI * 2);
      ctx.fill();
    } else if (g.type === "decoy") {
      const end = g.end_tick ?? g.det_tick + 15 * tr;
      if (tick > end) continue;
      ctx.fillStyle = "rgba(160,160,160,0.8)";
      ctx.fillRect(gx - 3, gy - 3, 6, 6);
    }
  }

  // ---- bomb
  const bomb = bombState(r, tick);
  if (bomb.last && bomb.last.pos && bomb.carrier < 0) {
    const [bx, by] = P(bomb.last.pos[0], bomb.last.pos[1]);
    const t = bomb.last.type;
    const blink = t === "planted" ? 0.5 + 0.5 * Math.sin((tick / tr) * Math.PI * 4) : 1;
    ctx.fillStyle = t === "defused" ? "#4fc27f" : t === "exploded" ? "#ff5d3b" : `rgba(229,96,90,${0.4 + 0.6 * blink})`;
    ctx.strokeStyle = "#000";
    ctx.lineWidth = 1;
    ctx.fillRect(bx - 5, by - 5, 10, 10);
    ctx.strokeRect(bx - 5, by - 5, 10, 10);
    if (t === "exploded" && (tick - bomb.last.tick) / tr < 1.5) {
      ctx.fillStyle = "rgba(255,93,59,0.35)";
      ctx.beginPath();
      ctx.arc(bx, by, U(500), 0, Math.PI * 2);
      ctx.fill();
    }
  }

  // ---- deaths and kill lines
  for (const kk of r.kills) {
    if (kk.tick > tick) break;
    if (kk.v && onLevel(kk.v[2])) {
      const [vx, vy] = P(kk.v[0], kk.v[1]);
      ctx.strokeStyle = kk.victim >= 0 ? SIDE_COLOR[sideOf(kk.victim)] : "#999";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(vx - 4, vy - 4);
      ctx.lineTo(vx + 4, vy + 4);
      ctx.moveTo(vx + 4, vy - 4);
      ctx.lineTo(vx - 4, vy + 4);
      ctx.stroke();
    }
    const age = (tick - kk.tick) / tr;
    if (kk.a && kk.v && age < KILL_LINE_S) {
      const [ax, ay] = P(kk.a[0], kk.a[1]);
      const [vx, vy] = P(kk.v[0], kk.v[1]);
      ctx.strokeStyle = `rgba(255,255,255,${0.9 * (1 - age / KILL_LINE_S)})`;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(vx, vy);
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  // ---- players
  const st = stateAt(r, tick);
  const shooting = new Set<number>();
  for (const [t, p] of r.shots) {
    if (t > tick) break;
    if (tick - t < 6) shooting.add(p);
  }
  const blinded = new Set<number>();
  for (const [t, p, dur] of r.blinds) {
    if (t > tick) break;
    if (tick < t + dur * tr) blinded.add(p);
  }
  const R = Math.max(5, Math.min(10, 6 * Math.sqrt(zoom)));
  ctx.font = "600 11px Inter, system-ui, sans-serif";
  ctx.textAlign = "center";
  for (const s of st) {
    if (!s.alive) continue;
    const pl = r.players[s.i];
    const [x, y] = P(s.x, s.y);
    const dim = onLevel(s.z) ? 1 : 0.3;
    ctx.globalAlpha = dim;
    const col = SIDE_COLOR[pl.side];
    const ang = (-s.yaw * Math.PI) / 180;
    // view direction
    ctx.strokeStyle = shooting.has(s.i) ? "#fff7b0" : "rgba(255,255,255,0.75)";
    ctx.lineWidth = shooting.has(s.i) ? 2.5 : 1.5;
    ctx.beginPath();
    ctx.moveTo(x + Math.cos(ang) * R, y + Math.sin(ang) * R);
    ctx.lineTo(x + Math.cos(ang) * (R + (shooting.has(s.i) ? 16 : 9)), y + Math.sin(ang) * (R + (shooting.has(s.i) ? 16 : 9)));
    ctx.stroke();
    if (blinded.has(s.i)) {
      ctx.fillStyle = "rgba(255,255,255,0.55)";
      ctx.beginPath();
      ctx.arc(x, y, R + 4, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.fillStyle = col;
    ctx.strokeStyle = s.i === follow ? "#fff" : "#0b0e13";
    ctx.lineWidth = s.i === follow ? 2.5 : 1.5;
    ctx.beginPath();
    ctx.arc(x, y, R, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    if (bomb.carrier === s.i) {
      ctx.fillStyle = "#e5605a";
      ctx.fillRect(x + R - 2, y - R - 2, 6, 6);
    }
    // hp bar
    const bw = 22;
    ctx.fillStyle = "rgba(0,0,0,0.6)";
    ctx.fillRect(x - bw / 2, y + R + 3, bw, 3);
    ctx.fillStyle = s.hp > 50 ? "#4fc27f" : s.hp > 20 ? "#f0a92e" : "#e5605a";
    ctx.fillRect(x - bw / 2, y + R + 3, (bw * Math.max(0, s.hp)) / 100, 3);
    // name
    ctx.fillStyle = "rgba(0,0,0,0.65)";
    const name = pl.name.length > 12 ? pl.name.slice(0, 11) + "…" : pl.name;
    ctx.fillText(name, x + 1, y - R - 4);
    ctx.fillStyle = "#e5e8ee";
    ctx.fillText(name, x, y - R - 5);
    ctx.globalAlpha = 1;
  }
  return st;
}

function roundClock(r: ReplayRound, tick: number): string {
  const tr = r.tickrate;
  const b = bombState(r, tick);
  if (b.planted && (!b.last || b.last.type === "planted" || b.last.type === "dropped" || b.last.type === "pickup")) {
    return `Bomba ${formatClock(BOMB_TIME_S - (tick - b.planted.tick) / tr)}`;
  }
  if (tick < r.freeze_end_tick) return `Freeze ${formatClock((r.freeze_end_tick - tick) / tr)}`;
  return formatClock(ROUND_TIME_S - (tick - r.freeze_end_tick) / tr);
}

export function ReplayViewer({ match, initialRound = null }: { match: MatchDetail; initialRound?: number | null }) {
  const index = useQuery({ queryKey: ["replay-index", match.id], queryFn: ({ signal }) => getReplayIndex(match.id, signal) });
  const [round, setRound] = useState(
    initialRound && initialRound >= 1 && initialRound <= match.rounds.length ? initialRound : 1,
  );
  const [pendingTick, setPendingTick] = useState<number | null>(null);
  const rq = useQuery({
    queryKey: ["replay", match.id, round],
    queryFn: ({ signal }) => getReplayRound(match.id, round, signal),
    enabled: !!index.data?.available,
    staleTime: Infinity,
  });

  if (index.isPending) return <Loading label="Replay yuklanmoqda…" />;
  if (index.isError) return <ErrorState error={index.error} onRetry={() => index.refetch()} />;
  const idx = index.data;
  if (!idx.available || !idx.map) {
    return (
      <div className="state">
        <strong>2D replay mavjud emas</strong>
        <span className="muted">
          {idx.status === "failed"
            ? `Tik ma'lumotlarini ajratib bo'lmadi: ${idx.error ?? ""}`
            : !idx.map
              ? "Bu xarita uchun radar ma'lumoti yo'q."
              : "Bu o'yin tik-tahlil qo'shilishidan oldin yuklangan. Demo hali bo'lsa: python -m csdemo.analytics backfill"}
        </span>
      </div>
    );
  }
  const jump = (h: Highlight) => {
    setRound(h.round);
    setPendingTick(Math.max(0, h.start_tick - 2 * 64));
  };
  return (
    <div className="replay">
      <div className="rp-rounds" role="tablist" aria-label="Raund">
        {match.rounds.map((r) => (
          <button
            key={r.number}
            type="button"
            className={`rp-round-btn win-${r.winner === "CT" ? "ct" : "t"}${r.number === round ? " active" : ""}`}
            onClick={() => {
              setRound(r.number);
              setPendingTick(null);
            }}
            title={`${r.number}-raund`}
          >
            {r.number}
          </button>
        ))}
      </div>
      {rq.isPending ? (
        <Loading label={`${round}-raund yuklanmoqda…`} />
      ) : rq.isError ? (
        <ErrorState error={rq.error} onRetry={() => rq.refetch()} />
      ) : (
        <ReplayPlayer
          key={`${round}`}
          data={rq.data}
          map={idx.map}
          highlights={match.highlights}
          startTick={pendingTick}
          onJump={jump}
          onNextRound={round < match.rounds.length ? () => setRound(round + 1) : undefined}
        />
      )}
    </div>
  );
}

function ReplayPlayer({
  data,
  map,
  highlights,
  startTick,
  onJump,
  onNextRound,
}: {
  data: ReplayRound;
  map: MapInfo;
  highlights: Highlight[];
  startTick: number | null;
  onJump: (h: Highlight) => void;
  onNextRound?: () => void;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const width = useWidth(wrapRef, 640);
  const size = Math.max(280, Math.min(width, 860));
  const upper = useImage(map.radar_url);
  const lower = useImage(map.radar_lower_url);
  const tStart = data.t0;
  const tEnd = data.t0 + (data.n - 1) * data.step;
  const initial = startTick !== null ? Math.min(Math.max(startTick, tStart), tEnd) : Math.max(tStart, data.freeze_end_tick - 64);
  const tickRef = useRef(initial);
  const [tick, setTick] = useState(initial);
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState(1);
  const [follow, setFollow] = useState(-1);
  const [levelMode, setLevelMode] = useState<Level>("auto");
  const [states, setStates] = useState<PlayerState[]>([]);
  const multi = map.lower_max_z !== null;

  const level: "upper" | "lower" = useMemo(() => {
    if (!multi) return "upper";
    if (levelMode !== "auto") return levelMode;
    const s = states.find((x) => x.i === follow && x.alive);
    if (s) return isLower(map, s.z) ? "lower" : "upper";
    const alive = states.filter((x) => x.alive);
    const low = alive.filter((x) => isLower(map, x.z)).length;
    return low > alive.length / 2 ? "lower" : "upper";
  }, [multi, levelMode, states, follow, map]);

  const render = useCallback(() => {
    const c = canvasRef.current;
    if (!c) return;
    const ctx = c.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    let view: View = { size, zoom: 1, cx: RADAR / 2, cy: RADAR / 2 };
    if (follow >= 0) {
      const s = stateAt(data, tickRef.current)[follow];
      if (s?.alive) {
        const [cx, cy] = toRadar(map, s.x, s.y);
        view = { size, zoom: 2, cx, cy };
      }
    }
    const st = draw(ctx, data, map, tickRef.current, view, { upper, lower }, level, follow, dpr);
    return st;
  }, [data, map, size, upper, lower, level, follow]);

  // canvas backing store
  useEffect(() => {
    const c = canvasRef.current;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    c.width = Math.round(size * dpr);
    c.height = Math.round(size * dpr);
    c.style.width = `${size}px`;
    c.style.height = `${size}px`;
    const st = render();
    if (st) setStates(st);
  }, [size, render]);

  // animation loop
  useEffect(() => {
    let raf = 0;
    let last = performance.now();
    let lastUi = 0;
    const loop = (now: number) => {
      const dt = (now - last) / 1000;
      last = now;
      if (playing) {
        tickRef.current = Math.min(tEnd, tickRef.current + dt * data.tickrate * speed);
        if (tickRef.current >= tEnd) setPlaying(false);
      }
      const st = render();
      if (now - lastUi > 100 || !playing) {
        lastUi = now;
        setTick(tickRef.current);
        if (st) setStates(st);
      }
      if (playing) raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [playing, speed, render, tEnd, data.tickrate]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.code === "Space" && (e.target as HTMLElement)?.tagName !== "INPUT") {
        e.preventDefault();
        setPlaying((p) => !p);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const seek = (t: number) => {
    tickRef.current = t;
    setTick(t);
    const st = render();
    if (st) setStates(st);
  };

  const roundHl = highlights.filter((h) => h.round === data.round);
  const kills = data.kills.filter((k) => k.tick <= tick);
  const teams: ("CT" | "T")[] = ["CT", "T"];

  return (
    <div className="rp-layout">
      <div className="rp-main" ref={wrapRef}>
        <div className="rp-canvas-wrap" style={{ width: size, height: size }}>
          <canvas ref={canvasRef} className="rp-canvas" data-testid="replay-canvas" data-tick={Math.round(tick)} />
          <div className="rp-overlay-top">
            <span className="rp-clock num" data-testid="replay-clock">{roundClock(data, tick)}</span>
            <span className="rp-round-label">{data.round}-raund</span>
          </div>
          {!map.radar_url && (
            <div className="rp-noradar muted">Radar rasmi o'rnatilmagan (python -m csdemo.maps fetch)</div>
          )}
        </div>
        <div className="rp-controls">
          <button type="button" className="btn btn-sm rp-play" onClick={() => {
            if (tickRef.current >= tEnd) seek(tStart);
            setPlaying((p) => !p);
          }} aria-label={playing ? "Pauza" : "Ijro"} data-testid="replay-play">
            {playing ? "❚❚ Pauza" : "▶ Ijro"}
          </button>
          <input
            type="range"
            className="rp-scrub"
            min={tStart}
            max={tEnd}
            step={1}
            value={Math.round(tick)}
            onChange={(e) => seek(Number(e.target.value))}
            aria-label="Vaqt"
            data-testid="replay-scrubber"
          />
          <div className="rp-speeds" role="group" aria-label="Tezlik">
            {SPEEDS.map((s) => (
              <button key={s} type="button" className={`btn btn-sm${s === speed ? " btn-primary" : " btn-ghost"}`} onClick={() => setSpeed(s)}>
                {s}x
              </button>
            ))}
          </div>
        </div>
        <div className="rp-controls rp-controls-2">
          <label className="rp-field">
            <span className="muted">Kuzatish</span>
            <select value={follow} onChange={(e) => setFollow(Number(e.target.value))} data-testid="replay-follow">
              <option value={-1}>Butun xarita</option>
              {data.players.map((p, i) => (
                <option key={p.steamid} value={i}>
                  {p.name} ({p.side})
                </option>
              ))}
            </select>
          </label>
          {multi && (
            <label className="rp-field">
              <span className="muted">Qavat</span>
              <select value={levelMode} onChange={(e) => setLevelMode(e.target.value as Level)}>
                <option value="auto">Avto ({level === "lower" ? "pastki" : "yuqori"})</option>
                <option value="upper">Yuqori</option>
                <option value="lower">Pastki</option>
              </select>
            </label>
          )}
          {roundHl.length > 0 && (
            <label className="rp-field">
              <span className="muted">Highlight</span>
              <select value="" onChange={(e) => {
                const h = roundHl.find((x) => x.id === Number(e.target.value));
                if (h) seek(Math.max(tStart, h.start_tick - 128));
              }}>
                <option value="">Tanlang…</option>
                {roundHl.map((h) => (
                  <option key={h.id} value={h.id}>{kindLabel(h.kind)} — {h.player_name}</option>
                ))}
              </select>
            </label>
          )}
          <label className="rp-field">
            <span className="muted">Boshqa raund highlight'i</span>
            <select value="" onChange={(e) => {
              const h = highlights.find((x) => x.id === Number(e.target.value));
              if (h && h.round === data.round) seek(Math.max(tStart, h.start_tick - 128));
              else if (h) onJump(h);
            }} data-testid="replay-jump">
              <option value="">Tanlang…</option>
              {highlights.map((h) => (
                <option key={h.id} value={h.id}>R{h.round}: {kindLabel(h.kind)} — {h.player_name}</option>
              ))}
            </select>
          </label>
          {onNextRound && tick >= tEnd && (
            <button type="button" className="btn btn-sm" onClick={onNextRound}>Keyingi raund →</button>
          )}
        </div>
        <div className="rp-timeline" aria-hidden>
          {data.kills.map((k, i) => (
            <button
              key={i}
              type="button"
              className={`rp-tl-kill side-${k.victim >= 0 && data.players[k.victim].side === "CT" ? "ct" : "t"}`}
              style={{ left: `${(100 * (k.tick - tStart)) / Math.max(1, tEnd - tStart)}%` }}
              title={`${data.players[k.attacker]?.name ?? "?"} → ${data.players[k.victim]?.name ?? "?"}`}
              onClick={() => seek(Math.max(tStart, k.tick - 3 * 64))}
              tabIndex={-1}
            />
          ))}
        </div>
      </div>
      <aside className="rp-side">
        {(data.buy.team1 || data.buy.team2) && (
          <div className="rp-buy muted">
            Xarid:{" "}
            {teams.map((side) => {
              const team = data.team1_side === side ? "team1" : "team2";
              const bt = data.buy[team];
              return (
                <span key={side} className={`side-text-${side.toLowerCase()}`}>
                  {side} {bt ? BUY_LABEL[bt] ?? bt : "—"} ${data.buy.equip?.[team] ?? "?"}{" "}
                </span>
              );
            })}
          </div>
        )}
        {teams.map((side) => (
          <div key={side} className="rp-team">
            <div className={`rp-team-head side-text-${side.toLowerCase()}`}>{side}</div>
            {data.players.map((p, i) => {
              if (p.side !== side) return null;
              const s = states[i];
              const alive = s?.alive ?? true;
              return (
                <button
                  key={p.steamid}
                  type="button"
                  className={`rp-prow${alive ? "" : " dead"}${follow === i ? " following" : ""}`}
                  onClick={() => setFollow(follow === i ? -1 : i)}
                  title="Kuzatish"
                >
                  <span className="rp-pname ellipsis">{p.name}</span>
                  <span className="rp-pweap muted ellipsis">{alive && s ? data.weapons[s.w] ?? "" : "o'lgan"}</span>
                  <span className="rp-hp">
                    <span className="rp-hp-bar" style={{ width: `${alive && s ? s.hp : 0}%` }} />
                  </span>
                  <span className="rp-money muted num">${p.start_money}</span>
                </button>
              );
            })}
          </div>
        ))}
        <div className="rp-feed">
          {kills.slice(-8).map((k, i) => {
            const a = data.players[k.attacker];
            const v = data.players[k.victim];
            return (
              <div key={i} className="rp-feed-row">
                <span className={`side-text-${(a?.side ?? "ct").toLowerCase()}`}>{a?.name ?? "dunyo"}</span>
                <span className="muted"> [{weaponLabel(k.weapon)}{k.headshot ? " HS" : ""}] </span>
                <span className={`side-text-${(v?.side ?? "ct").toLowerCase()}`}>{v?.name ?? "?"}</span>
              </div>
            );
          })}
        </div>
      </aside>
    </div>
  );
}
