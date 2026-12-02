import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { listPlayers } from "../api/analytics";
import { ErrorState, Loading } from "../components/States";
import "../components/analytics/analytics.css";
import { formatDate, mapName, ratingClass } from "../lib/format";

export default function PlayersPage() {
  const q = useQuery({ queryKey: ["players"], queryFn: ({ signal }) => listPlayers({}, signal) });
  const [filter, setFilter] = useState("");
  const [hideBots, setHideBots] = useState(true);
  const nav = useNavigate();
  useEffect(() => {
    document.title = "O'yinchilar · csdemo";
    return () => {
      document.title = "csdemo";
    };
  }, []);
  const rows = useMemo(
    () =>
      (q.data ?? []).filter(
        (p) => (!hideBots || !p.is_bot) && (!filter || p.name.toLowerCase().includes(filter.toLowerCase()) || p.steamid === filter),
      ),
    [q.data, filter, hideBots],
  );
  return (
    <div className="page">
      <h1 className="page-title">O'yinchilar</h1>
      <section className="panel">
        <div className="hm-controls">
          <input
            type="search"
            className="search"
            placeholder="Nom yoki SteamID bo'yicha qidirish"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            aria-label="Qidirish"
          />
          <label className="muted check">
            <input type="checkbox" checked={hideBots} onChange={(e) => setHideBots(e.target.checked)} /> Botlarni yashirish
          </label>
          <span className="muted">{rows.length} ta o'yinchi</span>
        </div>
        {q.isPending ? (
          <Loading />
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : rows.length === 0 ? (
          <div className="state muted">O'yinchilar topilmadi. Avval demo yuklang.</div>
        ) : (
          <div className="table-wrap">
            <table className="table" data-testid="players-table">
              <thead>
                <tr>
                  <th>O'yinchi</th>
                  <th className="c">O'yinlar</th>
                  <th className="c">G'alaba %</th>
                  <th className="c">Rating</th>
                  <th className="c">K/D</th>
                  <th className="c hide-sm">ADR</th>
                  <th className="hide-sm">Oxirgi o'yin</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((p) => (
                  <tr key={p.steamid} className="row-link" onClick={() => nav(`/players/${encodeURIComponent(p.steamid)}`)}>
                    <td>
                      <Link to={`/players/${encodeURIComponent(p.steamid)}`} className="player-name" onClick={(e) => e.stopPropagation()}>
                        {p.name}
                      </Link>
                    </td>
                    <td className="c num">{p.matches}</td>
                    <td className="c num">{p.winrate.toFixed(0)}%</td>
                    <td className={`c num rating ${ratingClass(p.rating)}`}>{p.rating.toFixed(2)}</td>
                    <td className="c num">{p.kd.toFixed(2)}</td>
                    <td className="c num hide-sm">{p.adr?.toFixed(1) ?? "—"}</td>
                    <td className="hide-sm muted nowrap">
                      {p.last_map ? mapName(p.last_map) : ""} · {formatDate(p.last_seen)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
