import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import type { Highlight } from "../api/types";
import {
  type Clip,
  type ClipOptions,
  type Fps,
  type Orientation,
  type Resolution,
  clipStatusLabel,
  getClip,
  isClipActive,
  requestClip,
} from "../api/clips";
import { kindLabel } from "../lib/format";
import { DEFAULT_EFFECTS } from "../api/montage";
import "../clips.css";

const RESOLUTIONS: Resolution[] = ["720p", "1080p", "1440p"];
const FPS: Fps[] = [60, 120];
const ORIENTATIONS: { value: Orientation; label: string; hint?: string }[] = [
  { value: "horizontal", label: "Gorizontal (16:9)" },
  { value: "vertical", label: "Vertikal (9:16)", hint: "nishon markazida, kill-feed bilan yoki xira fon" },
];

export function ClipProgress({ clip }: { clip: Clip }) {
  const pct = Math.round((clip.progress ?? 0) * 100);
  return (
    <div className={`clip-progress clip-status-${clip.status}`}>
      <div className="clip-progress-row">
        <span className="clip-status">{clipStatusLabel(clip.status)}</span>
        {isClipActive(clip.status) && clip.status !== "queued" && <span className="num muted">{pct}%</span>}
      </div>
      {isClipActive(clip.status) && (
        <div className="bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <div className={`bar-fill${clip.status === "queued" ? " bar-indeterminate" : ""}`} style={{ width: clip.status === "queued" ? undefined : `${pct}%` }} />
        </div>
      )}
      {clip.note && isClipActive(clip.status) && <span className="muted small">{clip.note}</span>}
      {clip.status === "failed" && <span className="error-text small">{clip.error}</span>}
    </div>
  );
}

export function ClipDialog({ highlight, onClose }: { highlight: Highlight; onClose: () => void }) {
  const [opts, setOpts] = useState<ClipOptions>({
    resolution: "1080p",
    fps: 60,
    orientation: "horizontal",
    framing: "crop",
    effects: { ...DEFAULT_EFFECTS },
  });
  const fx = opts.effects ?? DEFAULT_EFFECTS;
  const setFx = (patch: Partial<typeof fx>) => setOpts({ ...opts, effects: { ...fx, ...patch } });
  const [clipId, setClipId] = useState<number | null>(null);
  const qc = useQueryClient();
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const d = ref.current;
    if (d && !d.open) d.showModal();
  }, []);

  const create = useMutation({
    mutationFn: () => requestClip(highlight.id, opts),
    onSuccess: (c) => {
      setClipId(c.id);
      qc.invalidateQueries({ queryKey: ["clip-info"] });
      qc.invalidateQueries({ queryKey: ["clips"] });
    },
  });
  const clip = useQuery({
    queryKey: ["clip", clipId],
    queryFn: () => getClip(clipId!),
    enabled: clipId !== null,
    refetchInterval: (q) => (q.state.data && !isClipActive(q.state.data.status) ? false : 1500),
  });
  const current = clip.data ?? create.data;

  return (
    <dialog ref={ref} className="dialog" onClose={onClose} onCancel={onClose} aria-labelledby="clip-dialog-title">
      <form method="dialog" className="dialog-body" onSubmit={(e) => e.preventDefault()}>
        <h2 id="clip-dialog-title" className="dialog-title">Klip yozish</h2>
        <p className="muted">
          <span className={`kind kind-${highlight.kind}`}>{kindLabel(highlight.kind)}</span> {highlight.player_name} · Raund{" "}
          {highlight.round} · {Math.round((highlight.end_tick - highlight.start_tick) / 64)} s
        </p>

        {!current ? (
          <>
            <fieldset className="opt-group">
              <legend>Sifat</legend>
              {RESOLUTIONS.map((r) => (
                <label key={r} className={`chip${opts.resolution === r ? " on" : ""}`}>
                  <input type="radio" name="res" value={r} checked={opts.resolution === r} onChange={() => setOpts({ ...opts, resolution: r })} />
                  {r}
                </label>
              ))}
            </fieldset>
            <fieldset className="opt-group">
              <legend>Kadr tezligi</legend>
              {FPS.map((f) => (
                <label key={f} className={`chip${opts.fps === f ? " on" : ""}`}>
                  <input type="radio" name="fps" value={f} checked={opts.fps === f} onChange={() => setOpts({ ...opts, fps: f })} />
                  {f} FPS
                </label>
              ))}
            </fieldset>
            <fieldset className="opt-group">
              <legend>Yo'nalish</legend>
              {ORIENTATIONS.map((o) => (
                <label key={o.value} className={`chip${opts.orientation === o.value ? " on" : ""}`} title={o.hint}>
                  <input type="radio" name="ori" value={o.value} checked={opts.orientation === o.value} onChange={() => setOpts({ ...opts, orientation: o.value })} />
                  {o.label}
                </label>
              ))}
            </fieldset>
            {opts.orientation === "vertical" && (
              <fieldset className="opt-group">
                <legend>Vertikal kadr</legend>
                {([["crop", "Nishon markazida + kill-feed"], ["blur", "To'liq kadr, xira fon"]] as const).map(([v, l]) => (
                  <label key={v} className={`chip${opts.framing === v ? " on" : ""}`}>
                    <input type="radio" name="framing" checked={opts.framing === v} onChange={() => setOpts({ ...opts, framing: v })} />
                    {l}
                  </label>
                ))}
              </fieldset>
            )}
            <fieldset className="opt-group">
              <legend>Effektlar</legend>
              <label className={`chip${fx.slowmo === "kill" ? " on" : ""}`} title="Har bir kill atrofida 0.5x">
                <input type="checkbox" checked={fx.slowmo === "kill"} onChange={(e) => setFx({ slowmo: e.target.checked ? "kill" : "off", speed: 0.5 })} />
                Slow-mo
              </label>
              <label className={`chip${fx.xray ? " on" : ""}`}>
                <input type="checkbox" checked={fx.xray} onChange={(e) => setFx({ xray: e.target.checked })} />
                X-ray
              </label>
              <label className={`chip${fx.enemy_pov === "switch" ? " on" : ""}`} title="Kill oldidan raqib ko'zi bilan">
                <input type="checkbox" checked={fx.enemy_pov === "switch"} onChange={(e) => setFx({ enemy_pov: e.target.checked ? "switch" : "off" })} />
                Raqib POV
              </label>
              <label className={`chip${fx.hud === "none" ? " on" : ""}`}>
                <input type="checkbox" checked={fx.hud === "none"} onChange={(e) => setFx({ hud: e.target.checked ? "none" : "deathnotices" })} />
                HUDsiz
              </label>
            </fieldset>
            {create.isError && <p className="error-text">{(create.error as Error).message}</p>}
            <div className="dialog-actions">
              <button type="button" className="btn btn-ghost" onClick={() => ref.current?.close()}>
                Bekor qilish
              </button>
              <button type="button" className="btn btn-primary" disabled={create.isPending} onClick={() => create.mutate()}>
                {create.isPending ? "Yuborilmoqda…" : "Yozishni boshlash"}
              </button>
            </div>
          </>
        ) : (
          <>
            <ClipProgress clip={current} />
            {current.status === "done" && current.file_url && (
              <video className="dialog-video" src={current.file_url} controls preload="metadata" />
            )}
            <p className="muted small">
              Klip tayyor bo'lgach Telegram'ga ham yuboriladi (agar hisob ulangan bo'lsa). Barcha kliplar:{" "}
              <Link to="/clips">Kliplar</Link>
            </p>
            <div className="dialog-actions">
              <button type="button" className="btn" onClick={() => ref.current?.close()}>
                Yopish
              </button>
            </div>
          </>
        )}
      </form>
    </dialog>
  );
}
