import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { getMatchMetrics } from "../../api/analytics";
import type { MatchDetail, TeamKey } from "../../api/types";
import { BUY_LABEL, METRIC_GROUPS, fmtMetric, type MetricDef } from "../../lib/metrics";
import { ErrorState, Loading } from "../States";

const ECO_LETTER: Record<string, string> = { pistol: "P", eco: "E", force: "F", full: "B" };

function best(values: (number | null | undefined)[], d: MetricDef): number | null {
  const v = values.filter((x): x is number => typeof x === "number" && Number.isFinite(x));
  if (v.length < 2) return null;
  const lo = Math.min(...v),
    hi = Math.max(...v);
  if (lo === hi) return null;
  return d.lowerBetter ? lo : hi;
}

export function MetricsPanel({ match }: { match: MatchDetail }) {
  const q = useQuery({ queryKey: ["metrics", match.id], queryFn: ({ signal }) => getMatchMetrics(match.id, signal) });
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  if (!d.available) {
    return (
      <div className="state">
        <strong>Chuqur metrikalar mavjud emas</strong>
        <span className="muted">{d.status === "failed" ? d.error : "Bu o'yin tik-tahlil qo'shilishidan oldin yuklangan."}</span>
      </div>
    );
  }
  const teamName = (k: TeamKey) => match.teams.find((t) => t.key === k)?.name ?? k;
  const players = d.players;
  return (
    <div className="metrics">
      <section className="mt-economy">
        <h3 className="mt-title">Iqtisod (raundlar bo'yicha xarid turi)</h3>
        {(["team1", "team2"] as TeamKey[]).map((tk) => (
          <div key={tk} className="eco-row">
            <span className="eco-team ellipsis">{teamName(tk)}</span>
            <div className="eco-cells">
              {match.rounds.map((r) => {
                const e = d.economy[String(r.number)];
                const bt = e?.[tk];
                const won = r.winner_team === tk;
                return (
                  <span
                    key={r.number}
                    className={`eco-cell eco-${bt ?? "none"}${won ? " won" : ""}`}
                    title={`${r.number}-raund: ${bt ? BUY_LABEL[bt] : "—"} ($${e?.equip?.[tk] ?? "?"} o'rtacha)${won ? " — yutdi" : ""}`}
                  >
                    {bt ? ECO_LETTER[bt] : "·"}
                  </span>
                );
              })}
            </div>
          </div>
        ))}
        <div className="eco-legend muted">
          <span className="eco-cell eco-pistol">P</span> Pistol <span className="eco-cell eco-eco">E</span> Eco (&lt;$1500)
          <span className="eco-cell eco-force">F</span> Force ($1500–3499) <span className="eco-cell eco-full">B</span> Full buy (≥$3500)
          <span className="eco-cell won eco-none">·</span> yutilgan raund
        </div>
      </section>
      {METRIC_GROUPS.map((g) => (
        <section key={g.title} className="mt-group">
          <h3 className="mt-title">{g.title}</h3>
          {g.note && <p className="muted mt-note">{g.note}</p>}
          <div className="table-wrap">
            <table className="table mt-table">
              <thead>
                <tr>
                  <th className="name-col">O'yinchi</th>
                  {g.items.map((it) => (
                    <th key={it.key} className="c" title={it.title}>
                      <span className="mt-th">{it.label}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {players.map((p) => (
                  <tr key={p.steamid} className={`team-row-${p.team}`}>
                    <td className="name-col">
                      <Link to={`/players/${encodeURIComponent(p.steamid)}`} className="player-name ellipsis" title={p.name}>
                        <span className={`team-dot team-dot-${p.team}`} />
                        {p.name}
                      </Link>
                    </td>
                    {g.items.map((it) => {
                      const v = p.metrics?.[it.key];
                      const b = best(players.map((x) => x.metrics?.[it.key]), it);
                      return (
                        <td key={it.key} className={`c num${b !== null && v === b ? " good best" : ""}`}>
                          {fmtMetric(v, it)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}
      <p className="muted mt-note">
        Ta'riflar va manbalar: server/docs/metrics.md. Reyting darajalari (Premier/FACEIT) bo'yicha ochiq etalon qiymatlar
        topilmagani uchun taqqoslash ko'rsatilmaydi.
      </p>
    </div>
  );
}
