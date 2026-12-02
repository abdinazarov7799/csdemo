import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { getMatch, isPending, type UploadHandle } from "../api/client";
import { unfinishedUploads, uploadDemoResumable } from "../api/resumable";
import { statusLabel } from "../lib/format";
import { UploadIcon } from "./Icons";

const ACCEPT = ".dem,.gz,.zst,.bz2";
const ACCEPT_RE = /\.(dem|gz|zst|bz2)$/i;

type Phase =
  | { kind: "idle" }
  | { kind: "uploading"; file: File; progress: number; resumed?: boolean; retry?: number }
  | { kind: "processing"; file: File; matchId: number; status: string }
  | { kind: "error"; file?: File; message: string };

function formatSize(b: number) {
  if (b >= 1024 ** 3) return `${(b / 1024 ** 3).toFixed(2)} GB`;
  return `${(b / 1024 ** 2).toFixed(1)} MB`;
}

export function UploadBox() {
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [drag, setDrag] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const handleRef = useRef<UploadHandle | null>(null);
  const qc = useQueryClient();
  const [unfinished, setUnfinished] = useState<string[]>([]);

  // Leaving the page pauses the upload (no terminate): it can be resumed later.
  useEffect(
    () => () => {
      const h = handleRef.current;
      if (h) (h.pause ?? h.abort)();
    },
    [],
  );
  useEffect(() => {
    unfinishedUploads().then((u) => setUnfinished(u.map((x) => x.filename)));
  }, []);

  const matchId = phase.kind === "processing" ? phase.matchId : null;
  const poll = useQuery({
    queryKey: ["match", matchId],
    queryFn: ({ signal }) => getMatch(matchId!, signal),
    enabled: matchId != null,
    refetchInterval: (q) => (q.state.data && !isPending(q.state.data.status) ? false : 2000),
  });
  const polledStatus = poll.data?.status;

  useEffect(() => {
    if (polledStatus && !isPending(polledStatus)) {
      qc.invalidateQueries({ queryKey: ["matches"] });
    }
  }, [polledStatus, qc]);

  function start(file: File) {
    if (!ACCEPT_RE.test(file.name)) {
      setPhase({ kind: "error", file, message: "Faqat .dem, .dem.gz, .dem.zst yoki .dem.bz2 fayllar qabul qilinadi" });
      return;
    }
    setPhase({ kind: "uploading", file, progress: 0 });
    setUnfinished((u) => u.filter((n) => n !== file.name));
    const upd = (patch: Partial<Extract<Phase, { kind: "uploading" }>>) =>
      setPhase((cur) => (cur.kind === "uploading" ? { ...cur, ...patch } : cur));
    const h = uploadDemoResumable(file, {
      onProgress: (p) => upd({ progress: p, retry: undefined }),
      onResume: (resumed) => upd({ resumed }),
      onRetry: (n) => upd({ retry: n }),
    });
    handleRef.current = h;
    h.promise
      .then((res) => {
        setPhase({ kind: "processing", file, matchId: res.match_id, status: res.status });
        qc.invalidateQueries({ queryKey: ["matches"] });
      })
      .catch((e: Error & { status?: number }) => {
        if (e.status === -1) setPhase({ kind: "idle" });
        else setPhase({ kind: "error", file, message: e.message });
      })
      .finally(() => {
        handleRef.current = null;
      });
  }

  const onFiles = (files: FileList | null) => {
    const f = files?.[0];
    if (f) start(f);
    if (inputRef.current) inputRef.current.value = "";
  };

  const busy = phase.kind === "uploading" || (phase.kind === "processing" && isPending(polledStatus ?? phase.status));
  const status = phase.kind === "processing" ? (polledStatus ?? phase.status) : null;

  return (
    <section
      className={`upload panel${drag ? " drag" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        if (!busy) setDrag(true);
      }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDrag(false);
        if (!busy) onFiles(e.dataTransfer.files);
      }}
    >
      <div className="upload-row">
        <div className="upload-text">
          <h2>Demo yuklash</h2>
          <p className="muted">
            CS2 demo faylini tanlang yoki shu yerga tashlang (.dem, .dem.gz, .dem.zst, .dem.bz2)
          </p>
        </div>
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPT}
          hidden
          data-testid="upload-input"
          onChange={(e) => onFiles(e.target.files)}
        />
        <button type="button" className="btn btn-primary" disabled={busy} onClick={() => inputRef.current?.click()}>
          <UploadIcon /> Demo yuklash
        </button>
      </div>

      {phase.kind === "uploading" && (
        <div className="upload-progress">
          <div className="upload-meta">
            <span className="ellipsis">{phase.file.name}</span>
            <span className="num">
              {Math.round(phase.progress * 100)}% · {formatSize(phase.file.size)}
            </span>
          </div>
          {phase.resumed && <p className="muted small">Oldingi yuklash to'xtagan joyidan davom ettirilmoqda</p>}
          {phase.retry != null && (
            <p className="muted small" role="status">
              Aloqa uzildi, qayta ulanmoqda (urinish {phase.retry})…
            </p>
          )}
          <div
            className="progress"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(phase.progress * 100)}
          >
            <div className="progress-bar" style={{ width: `${phase.progress * 100}%` }} />
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => handleRef.current?.abort()}>
            Bekor qilish
          </button>
        </div>
      )}

      {phase.kind === "processing" && status && (
        <div className="upload-progress">
          <div className="upload-meta">
            <span className="ellipsis">{phase.file.name}</span>
            <span className={`status status-${status === "parsed" ? "ok" : status === "failed" ? "fail" : "wait"}`}>
              {isPending(status) && <span className="spinner spinner-sm" aria-hidden />}
              {statusLabel(status)}
            </span>
          </div>
          {isPending(status) && (
            <div className="progress progress-indeterminate">
              <div className="progress-bar" />
            </div>
          )}
          {status === "parsed" && (
            <Link className="btn btn-sm" to={`/matches/${phase.matchId}`}>
              O'yinni ochish →
            </Link>
          )}
          {status === "failed" && <p className="error-text">{poll.data?.error || "Demo tahlil qilinmadi"}</p>}
        </div>
      )}

      {phase.kind === "error" && (
        <div className="upload-progress">
          <p className="error-text" role="alert">
            {phase.file ? `${phase.file.name}: ` : ""}
            {phase.message}
          </p>
          {phase.file && ACCEPT_RE.test(phase.file.name) && (
            <button type="button" className="btn btn-sm" onClick={() => start(phase.file!)}>
              Davom ettirish
            </button>
          )}
        </div>
      )}

      {phase.kind === "idle" && unfinished.length > 0 && (
        <p className="muted small" data-testid="upload-unfinished">
          Tugallanmagan yuklash: {unfinished.join(", ")}. Shu faylni qayta tanlang — yuklash to'xtagan joyidan davom
          etadi.
        </p>
      )}
    </section>
  );
}
