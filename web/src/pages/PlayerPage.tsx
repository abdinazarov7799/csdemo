import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { getCompare, getProfile, listPlayers, type Compare, type Profile, type RecordRef } from "../api/analytics";
import { TrendChart } from "../components/analytics/TrendChart";
import "../components/analytics/analytics.css";
import { ErrorState, Loading, NotFound, isNotFound } from "../components/States";
import { formatDate, mapName, ratingClass, weaponLabel } from "../lib/format";
import { METRIC_GROUPS, fmtMetric } from "../lib/metrics";
import { PlayerKills } from "../components/montage/PlayerKills";

const fx = (v: number | null | undefined, d = 2) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(d));
const RESULT = { win: "G'", loss: "M", draw: "D" } as const;

function StatCard({ label, value, cls }: { label: string; value: string; cls?: string }) {
  return (
    <div className="stat-card">
      <span className="muted">{label}</span>
      <strong className={`num ${cls ?? ""}`}>{value}</strong>
    </div>
  );
}

function RecordItem({ label, r, render }: { label: string; r: RecordRef | null; render?: (r: RecordRef) => string }) {
  return (
    <li className="rec-item">
      <span className="muted">{label}</span>
      {r ? (
        <Link to={`/matches/${r.match_id}`} className="rec-val">
          <strong className="num">{render ? render(r) : String(r.value)}</strong>
          <span className="muted"> · {mapName(r.map)}</span>
        </Link>
      ) : (
        <span className="muted">—</span>
      )}
    </li>
  );
}

function ComparePanel({ me, vs }: { me: Profile; vs: string }) {
  const q = useQuery({ queryKey: ["compare", me.steamid, vs], queryFn: ({ signal }) => getCompare(me.steamid, vs, signal) });
  if (q.isPending) return <Loading label="Solishtirilmoqda…" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const c: Compare = q.data;
  const rows: { label: string; a: number | null; b: number | null; d?: number; lower?: boolean; fmt?: (v: number | null) => string }[] = [
    { label: "O'yinlar", a: c.a.aggregates.matches, b: c.b.aggregates.matches, d: 0 },
    { label: "G'alaba %", a: c.a.aggregates.winrate, b: c.b.aggregates.winrate, d: 1 },
    { label: "Rating", a: c.a.aggregates.rating, b: c.b.aggregates.rating },
    { label: "K/D", a: c.a.aggregates.kd, b: c.b.aggregates.kd },
    { label: "ADR", a: c.a.aggregates.adr, b: c.b.aggregates.adr, d: 1 },
    { label: "HS%", a: c.a.aggregates.hs_pct, b: c.b.aggregates.hs_pct, d: 1 },
    { label: "KAST%", a: c.a.aggregates.kast_pct, b: c.b.aggregates.kast_pct, d: 1 },
  ];
  for (const g of METRIC_GROUPS) {
    for (const it of g.items.slice(0, 6)) {
      rows.push({
        label: it.label,
        a: (c.a.metrics?.[it.key] as number | null) ?? null,
        b: (c.b.metrics?.[it.key] as number | null) ?? null,
        lower: it.lowerBetter,
        fmt: (v) => fmtMetric(v, it),
      });
    }
  }
  return (
    <div className="compare" data-testid="compare">
      <div className="cmp-head">
        <strong>{c.a.name}</strong>
        <span className="muted">vs</span>
        <Link to={`/players/${encodeURIComponent(c.b.steamid)}`}><strong>{c.b.name}</strong></Link>
      </div>
      <p className="muted">
        Birga {c.common_matches} o'yin (bir jamoada {c.same_team_matches}, raqib sifatida {c.opponent_matches}). Bir-birini
        o'ldirish: <strong className="num">{c.head_to_head.a_killed_b}</strong> : <strong className="num">{c.head_to_head.b_killed_a}</strong>
      </p>
      <div className="table-wrap">
        <table className="table cmp-table">
          <thead>
            <tr>
              <th className="name-col">Ko'rsatkich</th>
              <th className="c">{c.a.name}</th>
              <th className="c">{c.b.name}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const better = r.a !== null && r.b !== null && r.a !== r.b ? ((r.lower ? r.a < r.b : r.a > r.b) ? "a" : "b") : null;
              const f = r.fmt ?? ((v: number | null) => fx(v, r.d ?? 2));
              return (
                <tr key={r.label}>
                  <td className="name-col">{r.label}</td>
                  <td className={`c num${better === "a" ? " good" : ""}`}>{f(r.a)}</td>
                  <td className={`c num${better === "b" ? " good" : ""}`}>{f(r.b)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="trend-grid-wrap">
        <TrendChart points={c.a.trend} field="rating" label="Rating" baseline={1} compare={{ points: c.b.trend, name: c.b.name }} />
        <TrendChart points={c.a.trend} field="adr" label="ADR" digits={1} compare={{ points: c.b.trend, name: c.b.name }} />
      </div>
    </div>
  );
}

export default function PlayerPage() {
  const { steamid = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const vs = params.get("vs");
  const q = useQuery({ queryKey: ["player", steamid], queryFn: ({ signal }) => getProfile(steamid, signal), retry: (n, e) => !isNotFound(e) && n < 2 });
  const others = useQuery({ queryKey: ["players"], queryFn: ({ signal }) => listPlayers({}, signal) });

  useEffect(() => {
    if (q.data) document.title = `${q.data.name} · csdemo`;
    return () => {
      document.title = "csdemo";
    };
  }, [q.data]);

  if (q.isPending) return <Loading label="Profil yuklanmoqda…" />;
  if (q.isError) return isNotFound(q.error) ? <NotFound what="O'yinchi" /> : <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const p = q.data;
  const a = p.aggregates;
  const r = p.records;
  const mateIds = new Set(p.teammates.map((m) => m.steamid));
  const candidates = [
    ...p.teammates.map((m) => ({ steamid: m.steamid, label: `${m.name} (birga ${m.together})` })),
    ...(others.data ?? []).filter((o) => o.steamid !== p.steamid && !mateIds.has(o.steamid)).map((o) => ({ steamid: o.steamid, label: o.name })),
  ];

  return (
    <div className="page player-page">
      <Link to="/players" className="back-link">← O'yinchilar</Link>
      <header className="panel profile-head">
        <div>
          <h1 className="page-title">{p.name}</h1>
          <div className="muted">
            {p.is_bot ? "Bot" : <a href={`https://steamcommunity.com/profiles/${p.steamid}`} target="_blank" rel="noreferrer">Steam profili</a>}
            {p.aliases.length > 0 && <> · boshqa nomlar: {p.aliases.slice(0, 5).join(", ")}</>}
            {" "}· oxirgi o'yin {formatDate(p.last_seen)}
          </div>
        </div>
        <div className="stat-cards">
          <StatCard label="O'yinlar" value={String(a.matches)} />
          <StatCard label="G'alaba" value={`${a.wins}–${a.losses}${a.draws ? `–${a.draws}` : ""} (${fx(a.winrate, 0)}%)`} />
          <StatCard label="Rating" value={fx(a.rating)} cls={`rating ${ratingClass(a.rating ?? 1)}`} />
          <StatCard label="K/D" value={fx(a.kd)} />
          <StatCard label="ADR" value={fx(a.adr, 1)} />
          <StatCard label="HS%" value={`${fx(a.hs_pct, 0)}%`} />
          <StatCard label="KAST" value={`${fx(a.kast_pct, 0)}%`} />
          <StatCard label="Clutch" value={`${a.clutches_won}/${a.clutches_attempted}`} />
        </div>
      </header>

      <section className="panel">
        <h2 className="section-title">Dinamika (oxirgi {p.trend.length} o'yin)</h2>
        <div className="trend-grid-wrap">
          <TrendChart points={p.trend} field="rating" label="Rating" baseline={1} />
          <TrendChart points={p.trend} field="adr" label="ADR" digits={1} />
          <TrendChart points={p.trend} field="kd" label="K/D" baseline={1} />
          <TrendChart points={p.trend} field="hs_pct" label="HS%" digits={0} />
        </div>
      </section>

      <div className="match-columns">
        <section className="panel">
          <h2 className="section-title">Shaxsiy rekordlar</h2>
          <ul className="rec-list" data-testid="records">
            <RecordItem label="Eng ko'p kill" r={r.most_kills} />
            <RecordItem label="Eng yuqori ADR" r={r.highest_adr} render={(x) => fx(Number(x.value), 1)} />
            <RecordItem label="Eng yuqori rating" r={r.highest_rating} render={(x) => fx(Number(x.value))} />
            <RecordItem label="Eng ko'p zarar" r={r.most_damage} />
            <RecordItem label="Eng yaxshi HS% (10+ kill)" r={r.best_hs_pct} render={(x) => `${fx(Number(x.value), 0)}%`} />
            <RecordItem label="Eng uzoq kill" r={r.longest_kill} render={(x) => `${x.value} m (${weaponLabel(x.weapon ?? "")})`} />
            <RecordItem label="Eng yaxshi clutch" r={r.best_clutch} render={(x) => `${x.value} (${x.kills} kill)`} />
          </ul>
          <h3 className="mt-title">Eng yaxshi raundlar</h3>
          {r.best_rounds.length === 0 ? (
            <p className="muted">3+ kill'li raund hali yo'q</p>
          ) : (
            <ul className="rec-list">
              {r.best_rounds.map((b) => (
                <li key={`${b.match_id}-${b.round}`} className="rec-item">
                  <span>
                    <strong>{b.kills === 5 ? "ACE" : `${b.kills}K`}</strong> <span className="muted">({b.headshots} HS)</span>
                  </span>
                  <Link to={`/matches/${b.match_id}?tab=replay&rr=${b.round}`}>
                    {mapName(b.map)} · {b.round}-raund
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section className="panel">
          <h2 className="section-title">Xaritalar bo'yicha</h2>
          <div className="table-wrap">
            <table className="table" data-testid="per-map">
              <thead>
                <tr>
                  <th>Xarita</th>
                  <th className="c">O'yin</th>
                  <th className="c">G'alaba %</th>
                  <th className="c">Rating</th>
                  <th className="c">ADR</th>
                  <th className="c">K/D</th>
                  <th className="c">HS%</th>
                </tr>
              </thead>
              <tbody>
                {p.per_map.map((m) => (
                  <tr key={m.map}>
                    <td><span className={`map-chip map-${m.map}`}>{mapName(m.map)}</span></td>
                    <td className="c num">{m.matches} <span className="muted">({m.wins}–{m.losses})</span></td>
                    <td className="c num">{fx(m.winrate, 0)}%</td>
                    <td className={`c num rating ${ratingClass(m.rating ?? 1)}`}>{fx(m.rating)}</td>
                    <td className="c num">{fx(m.adr, 1)}</td>
                    <td className="c num">{fx(m.kd)}</td>
                    <td className="c num">{fx(m.hs_pct, 0)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section className="panel">
        <h2 className="section-title">
          Chuqur metrikalar {p.metrics?.matches_with_metrics ? <span className="count">{p.metrics.matches_with_metrics} o'yin</span> : null}
        </h2>
        {!p.metrics ? (
          <p className="muted">Tik-tahlilli o'yinlar yo'q.</p>
        ) : (
          <div className="metric-grid">
            {METRIC_GROUPS.map((g) => (
              <div key={g.title} className="metric-card">
                <h3 className="mt-title">{g.title}</h3>
                <dl>
                  {g.items.map((it) => (
                    <div key={it.key} className="metric-line" title={it.title}>
                      <dt>{it.label}</dt>
                      <dd className="num">{fmtMetric(p.metrics?.[it.key] as number | null, it)}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="panel">
        <h2 className="section-title">Do'st bilan solishtirish</h2>
        <div className="hm-controls">
          <select
            value={vs ?? ""}
            onChange={(e) => setParams(e.target.value ? { vs: e.target.value } : {}, { replace: true })}
            aria-label="Solishtirish uchun o'yinchi"
            data-testid="compare-select"
          >
            <option value="">O'yinchini tanlang…</option>
            {candidates.map((c) => (
              <option key={c.steamid} value={c.steamid}>{c.label}</option>
            ))}
          </select>
        </div>
        {vs && <ComparePanel me={p} vs={vs} />}
      </section>

      <div className="match-columns">
        <section className="panel">
          <h2 className="section-title">Oxirgi o'yinlar</h2>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Xarita</th>
                  <th className="c">Natija</th>
                  <th className="c">K-D-A</th>
                  <th className="c">ADR</th>
                  <th className="c">Rating</th>
                  <th>Sana</th>
                </tr>
              </thead>
              <tbody>
                {p.recent.map((m) => (
                  <tr key={m.match_id}>
                    <td><Link to={`/matches/${m.match_id}`}>{mapName(m.map)}</Link></td>
                    <td className={`c num ${m.result === "win" ? "win" : m.result === "loss" ? "loss" : ""}`}>
                      {RESULT[m.result]} {m.score}
                    </td>
                    <td className="c num">{m.kills}-{m.deaths}-{m.assists}</td>
                    <td className="c num">{fx(m.adr, 1)}</td>
                    <td className={`c num rating ${ratingClass(m.rating)}`}>{fx(m.rating)}</td>
                    <td className="nowrap muted">{formatDate(m.date)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <section className="panel">
          <h2 className="section-title">Birga o'ynaganlar</h2>
          <ul className="rec-list">
            {p.teammates.map((m) => (
              <li key={m.steamid} className="rec-item">
                <Link to={`/players/${encodeURIComponent(m.steamid)}`} className="ellipsis">{m.name}</Link>
                <span className="muted num">
                  jamoadosh {m.teammate} · raqib {m.opponent}{" "}
                  <button type="button" className="btn btn-sm btn-ghost" onClick={() => setParams({ vs: m.steamid }, { replace: true })}>
                    Solishtirish
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <PlayerKills steamid={p.steamid} />
    </div>
  );
}
