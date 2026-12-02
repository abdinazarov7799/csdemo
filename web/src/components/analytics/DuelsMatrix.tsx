import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { getDuels } from "../../api/analytics";
import type { MatchDetail } from "../../api/types";
import { ErrorState, Loading } from "../States";

type Kind = "kills" | "opening" | "headshots";

export function DuelsMatrix({ match }: { match: MatchDetail }) {
  const q = useQuery({ queryKey: ["duels", match.id], queryFn: ({ signal }) => getDuels(match.id, signal) });
  const [kind, setKind] = useState<Kind>("kills");
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  const rows = d.players.filter((p) => p.team === "team1");
  const cols = d.players.filter((p) => p.team === "team2");
  const m = d[kind];
  const get = (a: string, b: string) => m[a]?.[b] ?? 0;
  const max = Math.max(1, ...rows.flatMap((r) => cols.flatMap((c) => [get(r.steamid, c.steamid), get(c.steamid, r.steamid)])));
  const t1 = match.teams.find((t) => t.key === "team1")?.name ?? "1-jamoa";
  const t2 = match.teams.find((t) => t.key === "team2")?.name ?? "2-jamoa";

  return (
    <div className="duels">
      <div className="hm-controls">
        <div className="seg" role="group">
          {(
            [
              ["kills", "Barcha kill'lar"],
              ["opening", "Ochilish duellari"],
              ["headshots", "Headshot'lar"],
            ] as [Kind, string][]
          ).map(([k, label]) => (
            <button key={k} type="button" className={`btn btn-sm${kind === k ? " btn-primary" : " btn-ghost"}`} onClick={() => setKind(k)}>
              {label}
            </button>
          ))}
        </div>
        <span className="muted">Katakda: qator o'yinchisi ustun o'yinchisini necha marta o'ldirdi : aksincha</span>
      </div>
      <div className="table-wrap">
        <table className="table duels-table" data-testid="duels-table">
          <thead>
            <tr>
              <th className="name-col">
                <span className="muted">{t1} ↓ / {t2} →</span>
              </th>
              {cols.map((c) => (
                <th key={c.steamid} className="c duel-col">
                  <Link to={`/players/${encodeURIComponent(c.steamid)}`} className="ellipsis" title={c.name}>{c.name}</Link>
                </th>
              ))}
              <th className="c">Jami</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              let won = 0,
                lost = 0;
              return (
                <tr key={r.steamid}>
                  <td className="name-col">
                    <Link to={`/players/${encodeURIComponent(r.steamid)}`} className="player-name ellipsis" title={r.name}>{r.name}</Link>
                  </td>
                  {cols.map((c) => {
                    const a = get(r.steamid, c.steamid);
                    const b = get(c.steamid, r.steamid);
                    won += a;
                    lost += b;
                    const diff = a - b;
                    const alpha = (Math.abs(diff) / max) * 0.55 + (a + b ? 0.08 : 0);
                    const bg = diff > 0 ? `rgba(79,194,127,${alpha})` : diff < 0 ? `rgba(229,96,90,${alpha})` : a + b ? "rgba(255,255,255,0.06)" : "transparent";
                    return (
                      <td key={c.steamid} className="c num duel-cell" style={{ background: bg }} title={`${r.name} ${a} : ${b} ${c.name}`}>
                        {a + b ? (
                          <>
                            <strong>{a}</strong>
                            <span className="muted">:</span>
                            {b}
                          </>
                        ) : (
                          <span className="zero">·</span>
                        )}
                      </td>
                    );
                  })}
                  <td className={`c num ${won > lost ? "good" : won < lost ? "bad" : ""}`}>
                    {won}:{lost}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
