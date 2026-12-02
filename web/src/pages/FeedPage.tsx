import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { JOB_KIND_LABEL, getFeed } from "../api/montage";
import { ErrorState, Loading } from "../components/States";
import { formatDate, kindLabel } from "../lib/format";
import "../clips.css";
import "../components/montage/montage.css";

/** Friends feed: montages, round clips and highlight clips their owners marked as shared. */
export default function FeedPage() {
  const q = useQuery({ queryKey: ["feed"], queryFn: getFeed, refetchInterval: 30000 });
  useEffect(() => {
    document.title = "Do'stlar · csdemo";
    return () => {
      document.title = "csdemo";
    };
  }, []);
  return (
    <div className="page">
      <div className="page-head">
        <h1 className="page-title">Do'stlar lentasi</h1>
        <span className="muted">Do'stlaringiz ulashgan montajlar</span>
      </div>
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.length === 0 ? (
        <section className="panel state">
          <strong>Hozircha ulashilgan montaj yo'q</strong>
          <span className="muted">
            <Link to="/montage">Montaj</Link> sahifasida tayyor montaj ostidagi «Do'stlarga ko'rsatish»ni yoqing.
          </span>
        </section>
      ) : (
        <div className="job-list">
          {q.data.map((it) => (
            <article key={it.job_id ?? `clip-${it.clip.id}`} className="panel job-card" data-testid="feed-card">
              <div className="clip-title">
                <span className={`kind kind-${it.kind}`}>{JOB_KIND_LABEL[it.kind] ?? kindLabel(it.kind as never)}</span>
                <span className="ellipsis">{it.title}</span>
              </div>
              {it.clip.file_url && <video src={it.clip.file_url} controls preload="metadata" playsInline />}
              <span className="muted small">
                <Link to={`/players/${it.requested_by}`}>{it.clip.player_name}</Link> · {formatDate(it.finished_at)}
              </span>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
