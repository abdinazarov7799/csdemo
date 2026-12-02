import { useQuery } from "@tanstack/react-query";
import { getKills } from "../api/client";
import type { Kill, MatchDetail, Round } from "../api/types";
import { formatClock, reasonLabel, teamName, teamSideInRound, weaponLabel } from "../lib/format";
import { HeadshotIcon, ReasonIcon } from "./Icons";
import { ErrorState, Loading } from "./States";

function Markers({ k }: { k: Kill }) {
  const tags: [string, string, string][] = [];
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
  const side = (t: Kill["attacker_team"]) => (teamSideInRound(round, t) === "CT" ? "ct" : "t");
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
              const focus = focusSteamid != null && (k.attacker_steamid === focusSteamid);
              return (
                <li key={`${k.tick}-${i}`} className={`kf-row${focus ? " focus" : ""}`}>
                  <span className="kf-time num">{formatClock(k.time_in_round_s)}</span>
                  <span className="kf-main">
                    <span className={`kf-player side-text-${side(k.attacker_team)}`}>{k.attacker_name}</span>
                    {k.assister_name && (
                      <span className="kf-assist">
                        + <span className={`side-text-${side(k.attacker_team)}`}>{k.assister_name}</span>
                      </span>
                    )}
                    <span className="kf-weapon">
                      <span className="kf-arrow" aria-hidden>→</span>
                      {weaponLabel(k.weapon)}
                      <Markers k={k} />
                      <span className="kf-arrow" aria-hidden>→</span>
                    </span>
                    <span className={`kf-player side-text-${side(k.victim_team)}`}>{k.victim_name}</span>
                  </span>
                  <span className="kf-dist num">{k.distance_m != null ? `${k.distance_m.toFixed(1)} m` : ""}</span>
                </li>
              );
            })}
        </ol>
      )}
    </div>
  );
}
