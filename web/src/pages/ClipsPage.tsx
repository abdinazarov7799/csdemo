import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  type Clip,
  deleteClip,
  formatBytes,
  getMe,
  isClipActive,
  listClips,
  setClipShared,
  telegramLinkCode,
  telegramStatus,
} from "../api/clips";
import { ClipProgress } from "../components/ClipDialog";
import { ErrorState, Loading } from "../components/States";
import { formatDate, kindLabel, mapName } from "../lib/format";
import "../clips.css";

function ClipCard({ clip, canDelete }: { clip: Clip; canDelete: boolean }) {
  const qc = useQueryClient();
  const del = useMutation({
    mutationFn: () => deleteClip(clip.id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["clips"] }),
  });
  const share = useMutation({
    mutationFn: (v: boolean) => setClipShared(clip.id, v),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["clips"] });
      qc.invalidateQueries({ queryKey: ["feed"] });
    },
  });
  const vertical = clip.orientation === "vertical";
  return (
    <article className="clip-card panel" data-testid="clip-card">
      <div className={`clip-media${vertical ? " vertical" : ""}`}>
        {clip.status === "done" && clip.file_url ? (
          <video src={clip.file_url} controls preload="metadata" playsInline />
        ) : (
          <div className="clip-placeholder">
            <ClipProgress clip={clip} />
          </div>
        )}
      </div>
      <div className="clip-meta">
        <div className="clip-title">
          <span className={`kind kind-${clip.kind}`}>{kindLabel(clip.kind)}</span>
          <span className="ellipsis">{clip.player_name}</span>
        </div>
        <div className="muted small">
          {clip.kind === "montage" || clip.kind === "narezka" ? (
            <>{clip.detail}</>
          ) : (
            <>
              <Link to={`/matches/${clip.match_id}?round=${clip.round}`}>{mapName(clip.map ?? "")}</Link> · Raund {clip.round}
              {clip.detail && clip.detail.toLowerCase() !== clip.kind && clip.kind !== "round" ? ` · ${clip.detail}` : ""}
            </>
          )}
        </div>
        <div className="muted small num">
          {clip.resolution} · {clip.fps} FPS{vertical ? " · 9:16" : ""}
          {clip.duration_s ? ` · ${Math.round(clip.duration_s)} s` : ""}
          {clip.status === "done" ? ` · ${formatBytes(clip.file_size)}` : ""} · {formatDate(clip.created_at)}
        </div>
        <div className="clip-actions">
          {clip.status === "done" && clip.file_url && (
            <a className="btn btn-sm" href={`${clip.file_url}?download=1`} download>
              Yuklab olish
            </a>
          )}
          {canDelete && (
            <label className="toggle small" title="Boshqa do'stlar ham bu klipni ko'radi (Kliplar, lenta)">
              <input
                type="checkbox"
                data-testid="clip-share"
                checked={!!clip.shared}
                disabled={share.isPending}
                onChange={(e) => share.mutate(e.target.checked)}
              />{" "}
              Do'stlarga ko'rsatish
            </label>
          )}
          {canDelete && !(clip.status === "recording" || clip.status === "encoding") && (
            <button
              type="button"
              className="btn btn-sm btn-ghost danger"
              disabled={del.isPending}
              onClick={() => {
                if (confirm("Klipni o'chirishni tasdiqlaysizmi?")) del.mutate();
              }}
            >
              O'chirish
            </button>
          )}
        </div>
      </div>
    </article>
  );
}

function TelegramBox() {
  const st = useQuery({ queryKey: ["telegram"], queryFn: telegramStatus, refetchInterval: 5000 });
  const code = useMutation({ mutationFn: telegramLinkCode });
  if (!st.data) return null;
  return (
    <section className="panel tg-box">
      <h2 className="section-title">Telegram</h2>
      {st.data.linked ? (
        <p>
          ✅ Telegram ulangan{st.data.username ? ` (@${st.data.username})` : ""}. Tayyor kliplar botga yuboriladi.
        </p>
      ) : code.data ? (
        <div className="tg-code">
          <p>Botga quyidagi buyruqni yuboring (15 daqiqa amal qiladi):</p>
          <code className="code-big">/start {code.data.code}</code>
          {code.data.deep_link && (
            <a className="btn btn-primary btn-sm" href={code.data.deep_link} target="_blank" rel="noreferrer">
              Telegram'da ochish
            </a>
          )}
        </div>
      ) : (
        <div className="tg-code">
          <p className="muted">Kliplarni Telegram'da olish uchun hisobingizni botga ulang.</p>
          <button type="button" className="btn btn-sm" onClick={() => code.mutate()} disabled={code.isPending}>
            Telegram'ni ulash
          </button>
        </div>
      )}
    </section>
  );
}

export default function ClipsPage() {
  const [mine, setMine] = useState(false);
  const me = useQuery({ queryKey: ["me"], queryFn: getMe });
  const q = useQuery({
    queryKey: ["clips", mine],
    queryFn: () => listClips({ mine }),
    refetchInterval: (query) => (query.state.data?.some((c) => isClipActive(c.status)) ? 2000 : 15000),
  });

  return (
    <div className="page">
      <div className="page-head">
        <h1 className="page-title">Kliplar</h1>
        <label className="toggle">
          <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Faqat mening kliplarim
        </label>
      </div>
      <TelegramBox />
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.length === 0 ? (
        <section className="panel state">
          <strong>Hozircha kliplar yo'q</strong>
          <span className="muted">O'yin sahifasida highlight yonidagi «Klip yozish» tugmasini bosing.</span>
        </section>
      ) : (
        <div className="clip-grid">
          {q.data.map((c) => (
            <ClipCard key={c.id} clip={c} canDelete={!!me.data && (me.data.is_admin || me.data.steamid === c.requested_by)} />
          ))}
        </div>
      )}
    </div>
  );
}
