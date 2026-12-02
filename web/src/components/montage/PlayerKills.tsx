import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { type KillRow, searchKills } from "../../api/montage";
import { type BasketItem, basket, killKey, useBasket } from "../../lib/basket";
import { formatClock, formatDate, mapName, weaponLabel } from "../../lib/format";
import { HeadshotIcon } from "../Icons";
import { ErrorState, Loading } from "../States";
import "./montage.css";

const PAGE = 50;

export function toBasketItem(k: KillRow): Omit<BasketItem, "effects"> {
  return {
    key: killKey(k),
    kill_id: k.id,
    match_id: k.match_id,
    map: k.map,
    tickrate: k.tickrate,
    round: k.round,
    tick: k.tick,
    attacker_steamid: k.attacker_steamid ?? "",
    attacker_name: k.attacker_name ?? "?",
    victim_steamid: k.victim_steamid,
    victim_name: k.victim_name,
    weapon: k.weapon,
    headshot: k.headshot,
  };
}

/** Profile "Killar" list: filter by weapon / headshot / map and pick kills for a montage. */
export function PlayerKills({ steamid }: { steamid: string }) {
  const [weapon, setWeapon] = useState("");
  const [hs, setHs] = useState<"" | "1" | "0">("");
  const [map, setMap] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const picked = useBasket();
  const q = useQuery({
    queryKey: ["player-kills", steamid, weapon, hs, map, limit],
    queryFn: () => searchKills({ steamid, weapon, headshot: hs === "" ? null : hs === "1", map, limit }),
    placeholderData: keepPreviousData,
  });
  const sel = new Set(picked.map((p) => p.key));
  const rows = q.data?.kills ?? [];
  const selectable = rows.filter((k) => k.demo_available);

  return (
    <section className="panel" data-testid="player-kills">
      <h2 className="section-title">
        Killar <span className="count">{q.data?.total ?? "…"}</span>
      </h2>
      <div className="pk-filters">
        <select aria-label="Qurol" value={weapon} onChange={(e) => (setWeapon(e.target.value), setLimit(PAGE))}>
          <option value="">Barcha qurollar</option>
          {q.data?.weapons.map((w) => (
            <option key={w} value={w}>
              {weaponLabel(w)}
            </option>
          ))}
        </select>
        <select aria-label="Headshot" value={hs} onChange={(e) => (setHs(e.target.value as "" | "1" | "0"), setLimit(PAGE))}>
          <option value="">HS: hammasi</option>
          <option value="1">Faqat headshot</option>
          <option value="0">Headshot emas</option>
        </select>
        <select aria-label="Xarita" value={map} onChange={(e) => (setMap(e.target.value), setLimit(PAGE))}>
          <option value="">Barcha xaritalar</option>
          {q.data?.maps.map((m) => (
            <option key={m} value={m}>
              {mapName(m)}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="btn btn-sm"
          disabled={!selectable.length}
          onClick={() => basket.addMany(selectable.map(toBasketItem))}
        >
          Ko'rinayotganlarni tanlash
        </button>
        {picked.length > 0 && (
          <Link className="btn btn-sm btn-primary" to="/montage">
            Montajga o'tish ({picked.length})
          </Link>
        )}
      </div>
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : rows.length === 0 ? (
        <div className="state">
          <span className="muted">Filtrga mos kill topilmadi</span>
        </div>
      ) : (
        <div className="table-wrap">
          <table className="table pk-table">
            <thead>
              <tr>
                <th />
                <th>Xarita</th>
                <th>Sana</th>
                <th className="c">Raund</th>
                <th className="c">Vaqt</th>
                <th>Qurol</th>
                <th>Qurbon</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((k) => (
                <tr key={k.id} title={k.demo_available ? undefined : "Demo arxivda yo'q — yozib bo'lmaydi"}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label="Montaj uchun tanlash"
                      disabled={!k.demo_available}
                      checked={sel.has(killKey(k))}
                      onChange={() => basket.toggle(toBasketItem(k))}
                    />
                  </td>
                  <td>
                    <Link to={`/matches/${k.match_id}?round=${k.round}`}>{mapName(k.map)}</Link>
                  </td>
                  <td className="muted">{formatDate(k.played_at)}</td>
                  <td className="c num">{k.round}</td>
                  <td className="c num">{formatClock(k.time_in_round_s)}</td>
                  <td>
                    {weaponLabel(k.weapon)} {k.headshot && <HeadshotIcon width={12} height={12} aria-label="Headshot" />}
                    {k.wallbang ? " WB" : ""}
                    {k.noscope ? " NS" : ""}
                  </td>
                  <td>{k.victim_name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {q.data && q.data.total > rows.length && (
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => setLimit(limit + PAGE)}>
          Yana ko'rsatish ({q.data.total - rows.length})
        </button>
      )}
    </section>
  );
}
