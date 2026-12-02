import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getHeatmap, type HeatPoint, type MapInfo } from "../../api/analytics";
import type { MatchDetail } from "../../api/types";
import { RADAR, SIDE_COLOR, drawRadarBackground, isLower, toRadar, useImage, useWidth } from "../../lib/radar";
import { weaponLabel } from "../../lib/format";
import { ErrorState, Loading } from "../States";

type Mode = "heat" | "dots";

// black-body-ish palette for the density layer
function palette(v: number): [number, number, number] {
  const stops: [number, [number, number, number]][] = [
    [0, [30, 60, 200]],
    [0.35, [40, 200, 120]],
    [0.65, [250, 210, 40]],
    [1, [240, 50, 40]],
  ];
  for (let i = 1; i < stops.length; i++) {
    if (v <= stops[i][0]) {
      const [a, ca] = stops[i - 1];
      const [b, cb] = stops[i];
      const t = (v - a) / (b - a);
      return [0, 1, 2].map((k) => Math.round(ca[k] + (cb[k] - ca[k]) * t)) as [number, number, number];
    }
  }
  return stops[stops.length - 1][1];
}

function drawHeat(
  canvas: HTMLCanvasElement,
  size: number,
  map: MapInfo,
  img: HTMLImageElement | null,
  points: HeatPoint[],
  mode: Mode,
  level: "upper" | "lower",
) {
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(size * dpr);
  canvas.height = Math.round(size * dpr);
  canvas.style.width = `${size}px`;
  canvas.style.height = `${size}px`;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.save();
  ctx.scale(size / RADAR, size / RADAR);
  drawRadarBackground(ctx, img, RADAR);
  ctx.restore();
  const pts = points.filter((p) => map.lower_max_z === null || (isLower(map, p.z) ? "lower" : "upper") === level);
  const k = size / RADAR;
  if (mode === "dots") {
    for (const p of pts) {
      const [x, y] = toRadar(map, p.x, p.y);
      ctx.fillStyle = p.side ? SIDE_COLOR[p.side] : "#ccc";
      ctx.strokeStyle = "#000";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(x * k, y * k, p.headshot ? 5 : 4, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    return;
  }
  // density: accumulate alpha in an offscreen canvas, then colourise
  const W = Math.round(size * dpr);
  const off = document.createElement("canvas");
  off.width = W;
  off.height = W;
  const o = off.getContext("2d");
  if (!o) return;
  const r = Math.max(10, 26 * k) * dpr;
  for (const p of pts) {
    const [x, y] = toRadar(map, p.x, p.y);
    const g = o.createRadialGradient(x * k * dpr, y * k * dpr, 0, x * k * dpr, y * k * dpr, r);
    g.addColorStop(0, "rgba(0,0,0,0.35)");
    g.addColorStop(1, "rgba(0,0,0,0)");
    o.fillStyle = g;
    o.fillRect(x * k * dpr - r, y * k * dpr - r, 2 * r, 2 * r);
  }
  const data = o.getImageData(0, 0, W, W);
  const px = data.data;
  let max = 0;
  for (let i = 3; i < px.length; i += 4) max = Math.max(max, px[i]);
  if (max === 0) return;
  for (let i = 0; i < px.length; i += 4) {
    const a = px[i + 3];
    if (!a) continue;
    const v = a / max;
    const [cr, cg, cb] = palette(v);
    px[i] = cr;
    px[i + 1] = cg;
    px[i + 2] = cb;
    px[i + 3] = Math.round(70 + 170 * v);
  }
  o.putImageData(data, 0, 0);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.drawImage(off, 0, 0);
}

export function HeatmapView({ match }: { match: MatchDetail }) {
  const [type, setType] = useState<"kills" | "deaths">("kills");
  const [steamid, setSteamid] = useState<string>("");
  const [side, setSide] = useState<"" | "T" | "CT">("");
  const [mode, setMode] = useState<Mode>("heat");
  const [level, setLevel] = useState<"upper" | "lower">("upper");
  const q = useQuery({
    queryKey: ["heatmap", match.id, type, steamid],
    queryFn: ({ signal }) => getHeatmap(match.id, type, steamid || null, signal),
  });
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const width = useWidth(wrapRef, 640);
  const size = Math.max(280, Math.min(width, 760));
  const map = q.data?.map ?? null;
  const img = useImage(level === "lower" ? map?.radar_lower_url ?? map?.radar_url : map?.radar_url);
  const points = useMemo(() => (q.data?.points ?? []).filter((p) => !side || p.side === side), [q.data, side]);

  useEffect(() => {
    if (canvasRef.current && map) drawHeat(canvasRef.current, size, map, img, points, mode, level);
  }, [size, map, img, points, mode, level]);

  return (
    <div className="heatmap">
      <div className="hm-controls">
        <div className="seg" role="group" aria-label="Turi">
          <button type="button" className={`btn btn-sm${type === "kills" ? " btn-primary" : " btn-ghost"}`} onClick={() => setType("kills")}>Kill'lar</button>
          <button type="button" className={`btn btn-sm${type === "deaths" ? " btn-primary" : " btn-ghost"}`} onClick={() => setType("deaths")}>O'limlar</button>
        </div>
        <select value={steamid} onChange={(e) => setSteamid(e.target.value)} aria-label="O'yinchi" data-testid="heatmap-player">
          <option value="">Barcha o'yinchilar</option>
          {match.players.map((p) => (
            <option key={p.steamid} value={p.steamid}>{p.name}</option>
          ))}
        </select>
        <select value={side} onChange={(e) => setSide(e.target.value as "" | "T" | "CT")} aria-label="Tomon">
          <option value="">Ikkala tomon</option>
          <option value="CT">CT</option>
          <option value="T">T</option>
        </select>
        <div className="seg" role="group" aria-label="Ko'rinish">
          <button type="button" className={`btn btn-sm${mode === "heat" ? " btn-primary" : " btn-ghost"}`} onClick={() => setMode("heat")}>Issiqlik</button>
          <button type="button" className={`btn btn-sm${mode === "dots" ? " btn-primary" : " btn-ghost"}`} onClick={() => setMode("dots")}>Nuqtalar</button>
        </div>
        {map?.lower_max_z !== null && map && (
          <select value={level} onChange={(e) => setLevel(e.target.value as "upper" | "lower")} aria-label="Qavat">
            <option value="upper">Yuqori qavat</option>
            <option value="lower">Pastki qavat</option>
          </select>
        )}
        <span className="muted">{points.length} ta nuqta</span>
      </div>
      <div className="hm-body">
        <div ref={wrapRef} className="hm-canvas-wrap">
          {q.isPending ? (
            <Loading />
          ) : q.isError ? (
            <ErrorState error={q.error} onRetry={() => q.refetch()} />
          ) : !q.data.available || !map ? (
            <div className="state muted">Bu o'yin uchun pozitsiya ma'lumotlari yo'q</div>
          ) : (
            <canvas ref={canvasRef} data-testid="heatmap-canvas" />
          )}
        </div>
        <div className="hm-list">
          {points.slice(0, 40).map((p, i) => (
            <div key={i} className="hm-row">
              <span className="muted num">R{p.round}</span>
              <span className={`side-text-${(p.side ?? "ct").toLowerCase()} ellipsis`}>
                {match.players.find((x) => x.steamid === p.steamid)?.name ?? p.steamid}
              </span>
              <span className="muted ellipsis">
                {type === "kills" ? "→" : "←"} {p.other ?? ""} · {weaponLabel(p.weapon)}{p.headshot ? " · HS" : ""}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
