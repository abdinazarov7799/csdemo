import type { MatchDetail, Round, TeamKey } from "../api/types";
import { reasonLabel, teamName, teamSideInRound } from "../lib/format";
import { ReasonIcon } from "./Icons";

interface Segment {
  label: string;
  rounds: Round[];
  /** round numbers after which a thin separator is drawn inside the segment (OT halves) */
  innerBreaks: number[];
}

const REG_HALF = 12;
const OT_HALF = 3;

function buildSegments(rounds: Round[]): Segment[] {
  const sorted = [...rounds].sort((a, b) => a.number - b.number);
  const segs: Segment[] = [];
  const reg = 2 * REG_HALF;
  segs.push({ label: "1-yarim", rounds: sorted.filter((r) => r.number <= REG_HALF), innerBreaks: [] });
  segs.push({ label: "2-yarim", rounds: sorted.filter((r) => r.number > REG_HALF && r.number <= reg), innerBreaks: [] });
  const ot = sorted.filter((r) => r.number > reg);
  for (let i = 0; i * 2 * OT_HALF < ot.length; i++) {
    const start = reg + i * 2 * OT_HALF;
    segs.push({
      label: `OT ${i + 1}`,
      rounds: ot.filter((r) => r.number > start && r.number <= start + 2 * OT_HALF),
      innerBreaks: [start + OT_HALF],
    });
  }
  return segs.filter((s) => s.rounds.length > 0);
}

const sideCls = (s: string) => (s === "CT" ? "ct" : "t");

export function RoundTimeline({ match, selected, onSelect }: {
  match: MatchDetail;
  selected: number | null;
  onSelect: (round: number) => void;
}) {
  const segments = buildSegments(match.rounds);
  const teams: TeamKey[] = ["team1", "team2"];
  return (
    <div className="timeline">
      <div className="timeline-legend">
        <span><span className="legend-row">▲</span> {teamName(match, "team1")}</span>
        <span><span className="legend-row">▼</span> {teamName(match, "team2")}</span>
        <span className="legend-sep" />
        <span className="legend-item"><i className="sw sw-ct" />CT</span>
        <span className="legend-item"><i className="sw sw-t" />T</span>
      </div>
      <div className="timeline-segments">
        {segments.map((seg, si) => {
          const last = seg.rounds[seg.rounds.length - 1];
          return (
            <div key={seg.label} className="tl-seg" style={{ flexGrow: seg.rounds.length }}>
              <div className="tl-seg-label">
                {si > 0 && <span className="tl-sep-mark">{si === 1 ? "Tanaffus" : "OT"}</span>}
                {seg.label}
              </div>
              <div className="tl-seg-body">
                <div className="tl-scores">
                  <span className="num" title={teamName(match, "team1")}>{last.score_team1}</span>
                  <span className="num" title={teamName(match, "team2")}>{last.score_team2}</span>
                  <span />
                </div>
                {seg.rounds.map((r) => {
                  const wSide = sideCls(r.winner);
                  const isSel = selected === r.number;
                  const brk = seg.innerBreaks.includes(r.number - 1);
                  return (
                    <button
                      key={r.number}
                      type="button"
                      className={`tl-round${isSel ? " selected" : ""}${brk ? " ot-break" : ""}`}
                      aria-pressed={isSel}
                      aria-label={`Raund ${r.number}: ${teamName(match, r.winner_team)} (${r.winner}) — ${reasonLabel(r.reason)}, ${r.score_team1}:${r.score_team2}`}
                      title={`Raund ${r.number} · ${r.winner} g'alaba — ${reasonLabel(r.reason)} · ${r.score_team1}:${r.score_team2}`}
                      onClick={() => onSelect(r.number)}
                      data-round={r.number}
                    >
                      {teams.map((t) => {
                        const won = r.winner_team === t;
                        return (
                          <span key={t} className={`tl-cell side-bg-${sideCls(teamSideInRound(r, t))}${won ? ` won win-${wSide}` : ""}`}>
                            {won && <ReasonIcon reason={r.reason} width={12} height={12} />}
                          </span>
                        );
                      })}
                      <span className="tl-num num">{r.number}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
