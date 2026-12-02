import { Link } from "react-router-dom";
import type { TrendPoint } from "../../api/analytics";
import { mapName } from "../../lib/format";

/** Small hand-made SVG line chart (no chart library). */
export function TrendChart({
  points,
  field,
  label,
  digits = 2,
  baseline,
  compare,
}: {
  points: TrendPoint[];
  field: "rating" | "adr" | "kd" | "hs_pct";
  label: string;
  digits?: number;
  baseline?: number;
  compare?: { points: TrendPoint[]; name: string };
}) {
  const W = 320,
    H = 120,
    pad = { l: 34, r: 8, t: 10, b: 18 };
  const series = [points, ...(compare ? [compare.points] : [])];
  const vals = series.flatMap((s) => s.map((p) => p[field]));
  if (points.length === 0) return <div className="muted trend-empty">Ma'lumot yo'q</div>;
  let lo = Math.min(...vals, baseline ?? Infinity);
  let hi = Math.max(...vals, baseline ?? -Infinity);
  if (hi - lo < 1e-6) {
    lo -= 1;
    hi += 1;
  }
  const span = hi - lo;
  lo -= span * 0.08;
  hi += span * 0.08;
  const n = Math.max(...series.map((s) => s.length));
  const X = (i: number) => pad.l + (n <= 1 ? (W - pad.l - pad.r) / 2 : (i * (W - pad.l - pad.r)) / (n - 1));
  const Y = (v: number) => pad.t + ((hi - v) * (H - pad.t - pad.b)) / (hi - lo);
  const path = (s: TrendPoint[]) => s.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(p[field]).toFixed(1)}`).join(" ");
  const avg = points.reduce((a, p) => a + p[field], 0) / points.length;
  return (
    <figure className="trend">
      <figcaption>
        <span>{label}</span>
        <span className="muted num">o'rtacha {avg.toFixed(digits)}</span>
      </figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} className="trend-svg" role="img" aria-label={label}>
        {[hi - (hi - lo) * 0.08, (hi + lo) / 2, lo + (hi - lo) * 0.08].map((v, i) => (
          <g key={i}>
            <line x1={pad.l} x2={W - pad.r} y1={Y(v)} y2={Y(v)} className="trend-grid" />
            <text x={pad.l - 4} y={Y(v) + 3} className="trend-axis" textAnchor="end">
              {v.toFixed(field === "adr" || field === "hs_pct" ? 0 : 1)}
            </text>
          </g>
        ))}
        {baseline !== undefined && <line x1={pad.l} x2={W - pad.r} y1={Y(baseline)} y2={Y(baseline)} className="trend-base" />}
        {compare && <path d={path(compare.points)} className="trend-line trend-line-b" />}
        <path d={path(points)} className="trend-line" />
        {points.map((p, i) => (
          <Link key={p.match_id} to={`/matches/${p.match_id}`}>
            <circle cx={X(i)} cy={Y(p[field])} r={3.5} className={`trend-dot ${p.result}`}>
              <title>
                {mapName(p.map)} · {p.result === "win" ? "g'alaba" : p.result === "loss" ? "mag'lubiyat" : "durang"} · {p[field].toFixed(digits)}
              </title>
            </circle>
          </Link>
        ))}
      </svg>
      {compare && (
        <div className="trend-legend muted">
          <span className="sw-a" /> siz <span className="sw-b" /> {compare.name}
        </div>
      )}
    </figure>
  );
}
