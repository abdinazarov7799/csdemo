import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { isPending, listMatches } from "../api/client";
import type { MatchSummary } from "../api/types";
import { ErrorState, Loading } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { UploadBox } from "../components/UploadBox";
import { formatDate, formatDuration, mapName } from "../lib/format";

function Score({ m }: { m: MatchSummary }) {
  if (m.status !== "parsed") return <span className="muted">—</span>;
  const w1 = m.team1_score > m.team2_score;
  const w2 = m.team2_score > m.team1_score;
  return (
    <span className="score-inline num">
      <span className={w1 ? "win" : w2 ? "loss" : ""}>{m.team1_score}</span>
      <span className="muted">:</span>
      <span className={w2 ? "win" : w1 ? "loss" : ""}>{m.team2_score}</span>
    </span>
  );
}

export default function MatchesPage() {
  const navigate = useNavigate();
  const q = useQuery({
    queryKey: ["matches"],
    queryFn: ({ signal }) => listMatches(signal),
    refetchInterval: (query) => (query.state.data?.some((m) => isPending(m.status)) ? 2500 : false),
  });

  return (
    <div className="page">
      <h1 className="page-title">O'yinlar</h1>
      <UploadBox />

      <section className="panel">
        {q.isPending ? (
          <Loading />
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => q.refetch()} />
        ) : q.data.length === 0 ? (
          <div className="state">
            <strong>Hali o'yinlar yo'q</strong>
            <span className="muted">Birinchi demo faylingizni yuklang.</span>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="table matches-table">
              <thead>
                <tr>
                  <th>Xarita</th>
                  <th>Jamoalar</th>
                  <th className="c">Hisob</th>
                  <th className="hide-sm">Raundlar</th>
                  <th className="hide-sm">Davomiyligi</th>
                  <th>Yuklangan</th>
                  <th>Holat</th>
                </tr>
              </thead>
              <tbody>
                {q.data.map((m) => {
                  const href = `/matches/${m.id}`;
                  return (
                    <tr
                      key={m.id}
                      className="row-link"
                      tabIndex={0}
                      onClick={() => navigate(href)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") navigate(href);
                      }}
                    >
                      <td>
                        <span className={`map-chip map-${m.map || "unknown"}`}>{mapName(m.map)}</span>
                      </td>
                      <td className="teams-cell">
                        {m.team1_name || m.team2_name ? (
                          <>
                            <span className="ellipsis">{m.team1_name}</span>
                            <span className="muted vs">vs</span>
                            <span className="ellipsis">{m.team2_name}</span>
                          </>
                        ) : (
                          <span className="muted">#{m.id}</span>
                        )}
                      </td>
                      <td className="c">
                        <Score m={m} />
                      </td>
                      <td className="hide-sm num">{m.rounds || "—"}</td>
                      <td className="hide-sm">{formatDuration(m.duration_s)}</td>
                      <td className="nowrap">{formatDate(m.played_at ?? m.uploaded_at)}</td>
                      <td>
                        <StatusBadge status={m.status} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
