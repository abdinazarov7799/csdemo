import { useQuery } from "@tanstack/react-query";
import { getKills } from "../api/client";
import type { Kill, MatchDetail, Round } from "../api/types";
import "./montage/montage.css";
import { formatClock, reasonLabel, teamName, teamSideInRound, weaponLabel } from "../lib/format";
import { GlobeIcon, HeadshotIcon, ReasonIcon } from "./Icons";
import { ErrorState, Loading } from "./States";
import { basket, killKey, useBasket } from "../lib/basket";

type KillKind = "kill" | "world" | "suicide" | "teamkill";

export function killKind(k: Kill): KillKind {
  if (!k.attacker_steamid) return "world";
  if (k.attacker_steamid === k.victim_steamid) return "suicide";
  if (k.attacker_team && k.attacker_team === k.victim_team) return "teamkill";
  return "kill";
}

function Markers({ k, kind }: { k: Kill; kind: KillKind }) {
  const tags: [string, string, string][] = [];
  if (kind === "teamkill") tags.push(["tk", "TK", "O'z jamoadoshini o'ldirdi"]);
  if (k.noscope) tags.push(["noscope", "NS", "No-scope"]);
  if (k.wallbang) tags.push(["wallbang", "WB", "Devor orqali (wallbang)"]);
  if (k.through_smoke) tags.push(["smoke", "SMK", "Tutun orqali"]);
  if (k.attacker_blind) tags.push(["blind", "KO'R", "Hujumchi ko'r bo'lgan (flash)"]);
  return (
    <>
      {k.headshot && (
        <span className="marker marker-hs" title="Headshot">
          <HeadshotIcon width={13} height={13} />
          <span className="sr-only">Headshot</span>
        </span>
      )}
      {tags.map(([cls, txt, title]) => (
        <span key={cls} className={`marker marker-${cls}`} title={title}>
          {txt}
        </span>
      ))}
    </>
  );
}

export function KillFeed({ match, round, focusSteamid, onStep }: {
  match: MatchDetail;
  round: Round;
  focusSteamid: string | null;
  onStep: (delta: number) => void;
}) {
  const q = useQuery({
    queryKey: ["kills", match.id, round.number],
    queryFn: ({ signal }) => getKills(match.id, round.number, signal),
  });
  const sideCls = (t: Kill["attacker_team"]) => {
    const sd = teamSideInRound(round, t);
    return sd ? `side-text-${sd === "CT" ? "ct" : "t"}` : "side-text-none";
  };
  const picked = useBasket(); // phase 5: kill selection for montages (re-renders on change)
  const maxRound = match.rounds.length ? Math.max(...match.rounds.map((r) => r.number)) : round.number;
  const winSide = round.winner === "CT" ? "ct" : "t";

  return (
    <div className="killfeed">
      <div className="kf-head">
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => onStep(-1)} disabled={round.number <= 1} aria-label="Oldingi raund">
          ‹
        </button>
        <div className="kf-title">
          <h3>Raund {round.number}</h3>
          <span className={`kf-reason side-text-${winSide}`}>
            <ReasonIcon reason={round.reason} width={13} height={13} />
            {teamName(match, round.winner_team)} ({round.winner}) — {reasonLabel(round.reason)}
          </span>
        </div>
        <span className="kf-score num">
          {round.score_team1}:{round.score_team2}
        </span>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => onStep(1)} disabled={round.number >= maxRound} aria-label="Keyingi raund">
          ›
        </button>
      </div>

      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.length === 0 ? (
        <div className="state">
          <span className="muted">Bu raundda kill bo'lmagan</span>
        </div>
      ) : (
        <ol className="kf-list" data-testid="killfeed">
          {[...q.data]
            .sort((a, b) => a.tick - b.tick)
            .map((k, i) => {
              const kind = killKind(k);
              const focus = focusSteamid != null && k.attacker_steamid === focusSteamid;
              const victim = <span className={`kf-player ${sideCls(k.victim_team)}`}>{k.victim_name ?? "?"}</span>;
              return (
                <li key={`${k.tick}-${i}`} className={`kf-row kf-row--${kind}${focus ? " focus" : ""} kf-selectable`} data-kind={kind}>
                  <span className="kf-pick">
                    {kind === "kill" && k.attacker_steamid && (
                      <input
                        type="checkbox"
                        aria-label="Montaj uchun tanlash"
                        title="Montaj uchun tanlash"
                        data-testid="kf-pick"
                        checked={picked.some((p) => p.key === killKey({ ...k, match_id: match.id }))}
                        onChange={() =>
                          basket.toggle({
                            key: killKey({ ...k, match_id: match.id }),
                            match_id: match.id,
                            map: match.map,
                            tickrate: match.tickrate || 64,
                            round: k.round,
                            tick: k.tick,
                            attacker_steamid: k.attacker_steamid!,
                            attacker_name: k.attacker_name ?? "?",
                            victim_steamid: k.victim_steamid,
                            victim_name: k.victim_name,
                            weapon: k.weapon,
                            headshot: k.headshot,
                          })
                        }
                      />
                    )}
                  </span>
                  <span className="kf-time num">{formatClock(k.time_in_round_s)}</span>
                  <span className="kf-main">
                    {kind === "world" ? (
                      <span className="kf-world" title="Dunyo (yiqilish, bomba va h.k.)">
                        <GlobeIcon width={13} height={13} />
                        Dunyo
                      </span>
                    ) : kind !== "suicide" ? (
                      <span className={`kf-player ${sideCls(k.attacker_team)}`}>{k.attacker_name ?? "?"}</span>
                    ) : null}
                    {kind !== "world" && kind !== "suicide" && k.assister_name && (
                      <span className="kf-assist">
                        + <span className={sideCls(k.attacker_team)}>{k.assister_name}</span>
                      </span>
                    )}
                    {kind === "suicide" ? (
                      <>
                        {victim}
                        <span className="kf-weapon">
                          o'z-o'zini o'ldirdi
                          {k.weapon && k.weapon !== "world" ? ` (${weaponLabel(k.weapon)})` : ""}
                        </span>
                      </>
                    ) : (
                      <>
                        <span className="kf-weapon">
                          <span className="kf-arrow" aria-hidden>→</span>
                          {weaponLabel(k.weapon)}
                          <Markers k={k} kind={kind} />
                          <span className="kf-arrow" aria-hidden>→</span>
                        </span>
                        {victim}
                      </>
                    )}
                  </span>
                  <span className="kf-dist num">{kind !== "world" && kind !== "suicide" && k.distance_m != null ? `${k.distance_m.toFixed(1)} m` : ""}</span>
                </li>
              );
            })}
        </ol>
      )}
    </div>
  );
}
