import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Player, Team } from "../api/types";
import { ratingClass } from "../lib/format";

type SortDir = "asc" | "desc";
interface Col {
  key: string;
  label: string;
  title: string;
  value: (p: Player) => number | string;
  render?: (p: Player) => ReactNode;
  cls?: (p: Player) => string;
  group?: "multi";
}

const fx = (n: number, d: number) => (Number.isFinite(n) ? n.toFixed(d) : "—");
const plusMinus = (p: Player) => p.kills - p.deaths;

const COLS: Col[] = [
  { key: "name", label: "O'yinchi", title: "O'yinchi nomi", value: (p) => p.name.toLowerCase() },
  { key: "kills", label: "K", title: "Kills", value: (p) => p.kills },
  { key: "deaths", label: "D", title: "Deaths", value: (p) => p.deaths },
  { key: "assists", label: "A", title: "Assists", value: (p) => p.assists },
  {
    key: "pm", label: "+/-", title: "Kills − Deaths", value: plusMinus,
    render: (p) => (plusMinus(p) > 0 ? `+${plusMinus(p)}` : String(plusMinus(p))),
    cls: (p) => (plusMinus(p) > 0 ? "good" : plusMinus(p) < 0 ? "bad" : ""),
  },
  { key: "kd", label: "K/D", title: "Kill/Death nisbati", value: (p) => p.kd, render: (p) => fx(p.kd, 2) },
  { key: "adr", label: "ADR", title: "Raundiga o'rtacha zarar", value: (p) => p.adr, render: (p) => fx(p.adr, 1) },
  { key: "hs", label: "HS%", title: "Headshot foizi", value: (p) => p.hs_pct, render: (p) => `${fx(p.hs_pct, 0)}%` },
  { key: "kast", label: "KAST", title: "Kill / Assist / Survive / Trade raundlar foizi", value: (p) => p.kast_pct, render: (p) => `${fx(p.kast_pct, 0)}%` },
  { key: "rating", label: "Rating", title: "HLTV 2.0 uslubidagi reyting (taxminiy)", value: (p) => p.rating, render: (p) => fx(p.rating, 2), cls: (p) => `rating ${ratingClass(p.rating)}` },
  { key: "mk2", label: "2K", title: "Raundda 2 ta kill", value: (p) => p.mk_2k, group: "multi" },
  { key: "mk3", label: "3K", title: "Raundda 3 ta kill", value: (p) => p.mk_3k, group: "multi" },
  { key: "mk4", label: "4K", title: "Raundda 4 ta kill", value: (p) => p.mk_4k, group: "multi" },
  { key: "mk5", label: "5K", title: "Ace", value: (p) => p.mk_5k, group: "multi" },
  {
    key: "clutch", label: "Clutch", title: "Yutilgan / urinilgan clutch'lar",
    value: (p) => p.clutches_won * 100 + p.clutches_attempted,
    render: (p) => <>{p.clutches_won}<span className="muted">/{p.clutches_attempted}</span></>,
  },
  {
    key: "fk", label: "FK", title: "Birinchi kill / birinchi o'lim", value: (p) => p.first_kills,
    render: (p) => <>{p.first_kills}<span className="muted">/{p.first_deaths}</span></>,
  },
];

function TeamTable({ team, players, sort, onSort }: {
  team: Team;
  players: Player[];
  sort: { key: string; dir: SortDir };
  onSort: (key: string) => void;
}) {
  const sorted = useMemo(() => {
    const col = COLS.find((c) => c.key === sort.key) ?? COLS[0];
    const mul = sort.dir === "asc" ? 1 : -1;
    return [...players].sort((a, b) => {
      const va = col.value(a), vb = col.value(b);
      const c = typeof va === "string" ? va.localeCompare(String(vb)) : va - (vb as number);
      return c !== 0 ? c * mul : b.rating - a.rating;
    });
  }, [players, sort]);

  const side = team.start_side === "CT" ? "ct" : "t";
  return (
    <div className="sb-team">
      <div className={`sb-team-head side-${side}`}>
        <span className="sb-team-name ellipsis">{team.name}</span>
        <span className={`side-badge side-${side}`} title="Boshlang'ich tomon">{team.start_side}</span>
        <span className="sb-team-score num">{team.score}</span>
      </div>
      <div className="table-wrap scoreboard-wrap" data-testid="scoreboard-wrap">
        <table className="table scoreboard">
          <thead>
            <tr>
              {COLS.map((c) => {
                const active = sort.key === c.key;
                return (
                  <th
                    key={c.key}
                    className={`${c.key === "name" ? "name-col" : "c"}${c.group ? " mk" : ""}${active ? " sorted" : ""}`}
                    aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
                    title={c.title}
                  >
                    <button type="button" className="th-btn" onClick={() => onSort(c.key)}>
                      {c.label}
                      <span className="sort-arrow" aria-hidden>
                        {active ? (sort.dir === "asc" ? "▲" : "▼") : ""}
                      </span>
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {sorted.map((p) => (
              <tr key={p.steamid}>
                {COLS.map((c) =>
                  c.key === "name" ? (
                    <td key={c.key} className="name-col">
                      <Link to={`/players/${encodeURIComponent(p.steamid)}`} className="player-name ellipsis" title={p.name}>{p.name}</Link>
                    </td>
                  ) : (
                    <td key={c.key} className={`c num${c.group ? " mk" : ""} ${c.cls?.(p) ?? ""}${sort.key === c.key ? " sorted" : ""}`}>
                      {c.render ? c.render(p) : (c.value(p) as number) || <span className="zero">0</span>}
                    </td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function Scoreboard({ teams, players }: { teams: Team[]; players: Player[] }) {
  const [sort, setSort] = useState<{ key: string; dir: SortDir }>({ key: "rating", dir: "desc" });
  const onSort = (key: string) =>
    setSort((s) => (s.key === key ? { key, dir: s.dir === "desc" ? "asc" : "desc" } : { key, dir: key === "name" ? "asc" : "desc" }));

  return (
    <div className="scoreboard-grid">
      {teams.map((t) => (
        <TeamTable key={t.key} team={t} players={players.filter((p) => p.team === t.key)} sort={sort} onSort={onSort} />
      ))}
    </div>
  );
}
