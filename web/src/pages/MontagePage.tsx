import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import type { Fps, Orientation, Resolution } from "../api/clips";
import { formatBytes, getMe } from "../api/clips";
import {
  type Effects,
  type Framing,
  type Job,
  type JobIn,
  type JobKind,
  type SegmentIn,
  type Transition,
  JOB_KIND_LABEL,
  JOB_STATUS_LABEL,
  createJob,
  deleteJob,
  deleteMusic,
  isJobActive,
  listJobs,
  listMusic,
  patchJob,
  uploadMusic,
} from "../api/montage";
import { ErrorState, Loading } from "../components/States";
import { type BasketItem, basket, useBasket } from "../lib/basket";
import { formatDate, mapName, weaponLabel } from "../lib/format";
import "../clips.css";
import "../components/montage/montage.css";

const SLOWMO_CHOICES: { value: string; label: string; slowmo: Effects["slowmo"]; speed: Effects["speed"] }[] = [
  { value: "off", label: "Yo'q", slowmo: "off", speed: 0.5 },
  { value: "kill-0.5", label: "Kill atrofida 0.5x", slowmo: "kill", speed: 0.5 },
  { value: "kill-0.25", label: "Kill atrofida 0.25x", slowmo: "kill", speed: 0.25 },
  { value: "all-0.5", label: "Butun segment 0.5x", slowmo: "all", speed: 0.5 },
  { value: "all-0.25", label: "Butun segment 0.25x", slowmo: "all", speed: 0.25 },
];
const slowmoValue = (e: Effects) => (e.slowmo === "off" ? "off" : `${e.slowmo}-${e.speed}`);

function Chips<T extends string | number>({ legend, value, options, onChange, name }: {
  legend: string;
  name: string;
  value: T;
  options: { value: T; label: string; title?: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <fieldset className="opt-group">
      <legend>{legend}</legend>
      {options.map((o) => (
        <label key={String(o.value)} className={`chip${value === o.value ? " on" : ""}`} title={o.title}>
          <input type="radio" name={name} checked={value === o.value} onChange={() => onChange(o.value)} />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

function SegmentRow({ item, index, total, dragIndex, overIndex, onDragStart, onDragOver, onDrop, onDragEnd }: {
  item: BasketItem;
  index: number;
  total: number;
  dragIndex: number | null;
  overIndex: number | null;
  onDragStart: (i: number) => void;
  onDragOver: (i: number) => void;
  onDrop: (i: number) => void;
  onDragEnd: () => void;
}) {
  const e = item.effects;
  const set = (patch: Partial<Effects>) => basket.setEffects(item.key, { ...e, ...patch });
  return (
    <li
      className={`seg-row${dragIndex === index ? " dragging" : ""}${overIndex === index && dragIndex !== index ? " drop-target" : ""}`}
      draggable
      onDragStart={(ev) => {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", String(index));
        onDragStart(index);
      }}
      onDragOver={(ev) => {
        ev.preventDefault();
        onDragOver(index);
      }}
      onDrop={(ev) => {
        ev.preventDefault();
        onDrop(index);
      }}
      onDragEnd={onDragEnd}
      data-testid="seg-row"
    >
      <span className="seg-handle" aria-hidden title="Sudrab tartibini o'zgartiring">
        ⋮⋮
      </span>
      <span className="seg-num num">{index + 1}</span>
      <div className="seg-main">
        <div className="seg-title">
          <strong className="ellipsis">{item.attacker_name}</strong>
          <span className="muted">
            {weaponLabel(item.weapon)}
            {item.headshot ? " (HS)" : ""} → {item.victim_name ?? "?"}
          </span>
          <span className="muted small">
            {mapName(item.map)} · Raund {item.round}
          </span>
        </div>
        <div className="seg-fx">
          <label>
            Slow-mo
            <select className="mini-select" value={slowmoValue(e)} onChange={(ev) => {
              const c = SLOWMO_CHOICES.find((x) => x.value === ev.target.value)!;
              set({ slowmo: c.slowmo, speed: c.speed });
            }}>
              {SLOWMO_CHOICES.map((c) => (
                <option key={c.value} value={c.value}>{c.label}</option>
              ))}
            </select>
          </label>
          <label>
            HUD
            <select className="mini-select" value={e.hud ?? "deathnotices"} onChange={(ev) => set({ hud: ev.target.value as Effects["hud"] })}>
              <option value="full">To'liq</option>
              <option value="deathnotices">Faqat kill-feed</option>
              <option value="none">HUDsiz</option>
            </select>
          </label>
          <label>
            Raqib POV
            <select className="mini-select" value={e.enemy_pov} onChange={(ev) => set({ enemy_pov: ev.target.value as Effects["enemy_pov"] })}>
              <option value="off">Yo'q</option>
              <option value="switch">Kill oldidan raqib ko'zi bilan</option>
              <option value="replay">Keyin raqib ko'zi bilan takror</option>
            </select>
          </label>
          <label>
            <input type="checkbox" checked={e.xray} onChange={(ev) => set({ xray: ev.target.checked })} /> X-ray
          </label>
          <label>
            <input type="checkbox" checked={!!e.voice} onChange={(ev) => set({ voice: ev.target.checked })} /> Ovozli chat
          </label>
          <label title="Kill-feed'da o'yinchining killari ajratib ko'rsatiladi">
            <input type="checkbox" checked={e.highlight_kills} onChange={(ev) => set({ highlight_kills: ev.target.checked })} /> Kill-feed ajratish
          </label>
        </div>
      </div>
      <div className="seg-actions">
        <button type="button" className="btn btn-ghost btn-sm" aria-label="Yuqoriga" disabled={index === 0} onClick={() => basket.move(index, index - 1)}>
          ↑
        </button>
        <button type="button" className="btn btn-ghost btn-sm" aria-label="Pastga" disabled={index === total - 1} onClick={() => basket.move(index, index + 1)}>
          ↓
        </button>
        <button type="button" className="btn btn-ghost btn-sm danger" aria-label="Olib tashlash" onClick={() => basket.remove(item.key)}>
          ✕
        </button>
      </div>
    </li>
  );
}

export function buildSegments(items: BasketItem[], pre: number, post: number): SegmentIn[] {
  return items.map((it) => ({
    match_id: it.match_id,
    steamid: it.attacker_steamid,
    start_tick: Math.max(0, Math.round(it.tick - pre * it.tickrate)),
    end_tick: Math.round(it.tick + post * it.tickrate),
    round: it.round,
    label: `${weaponLabel(it.weapon)} → ${it.victim_name ?? "?"}`,
    kills: [{ tick: it.tick, victim_steamid: it.victim_steamid, victim_name: it.victim_name }],
    effects: it.effects,
  }));
}

/** Rough length estimate (the server merges overlapping kills of one player the same way). */
export function estimateSeconds(items: BasketItem[], pre: number, post: number, transition: Transition, xfade: number, merge: boolean): number {
  type Group = { key: string; start: number; end: number; tr: number; kills: number; e: Effects };
  const groups: Group[] = [];
  for (const it of items) {
    const key = `${it.match_id}:${it.attacker_steamid}:${JSON.stringify(it.effects)}`;
    const start = it.tick - pre * it.tickrate;
    const end = it.tick + post * it.tickrate;
    const last = groups[groups.length - 1];
    if (merge && last && last.key === key && start >= last.start && start <= last.end + it.tickrate) {
      last.end = Math.max(last.end, end);
      last.kills += 1;
    } else {
      groups.push({ key, start, end, tr: it.tickrate, kills: 1, e: it.effects });
    }
  }
  let total = 0;
  let n = 0;
  for (const g of groups) {
    let d = (g.end - g.start) / g.tr;
    if (g.e.slowmo === "all") d /= g.e.speed;
    if (g.e.slowmo === "kill") d += g.kills * 1.0 * (1 / g.e.speed - 1);
    total += d;
    n += 1;
    if (g.e.enemy_pov === "replay") {
      total += g.kills * 3.6;
      n += g.kills;
    }
  }
  if (transition === "crossfade" && n > 1) total -= xfade * (n - 1);
  return Math.max(total, 0);
}

function MusicPicker({ musicId, setMusicId }: { musicId: number | null; setMusicId: (id: number | null) => void }) {
  const qc = useQueryClient();
  const music = useQuery({ queryKey: ["music"], queryFn: listMusic });
  const fileRef = useRef<HTMLInputElement>(null);
  const up = useMutation({
    mutationFn: uploadMusic,
    onSuccess: (t) => {
      qc.invalidateQueries({ queryKey: ["music"] });
      setMusicId(t.id);
    },
  });
  const del = useMutation({
    mutationFn: deleteMusic,
    onSuccess: () => {
      setMusicId(null);
      qc.invalidateQueries({ queryKey: ["music"] });
    },
  });
  const current = music.data?.find((t) => t.id === musicId) ?? null;
  return (
    <div className="mt-form" data-testid="music-picker">
      <div className="music-row">
        <select aria-label="Musiqa" value={musicId ?? ""} onChange={(e) => setMusicId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Musiqasiz</option>
          {music.data?.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name} ({Math.round(t.duration_s)} s)
            </option>
          ))}
        </select>
        <button type="button" className="btn btn-sm" disabled={up.isPending} onClick={() => fileRef.current?.click()}>
          {up.isPending ? "Yuklanmoqda…" : "Musiqa yuklash"}
        </button>
        <input
          ref={fileRef}
          type="file"
          hidden
          accept="audio/*,.m4a,.mp3,.ogg,.wav,.aac"
          data-testid="music-input"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) up.mutate(f);
            e.target.value = "";
          }}
        />
        {current && (
          <button type="button" className="btn btn-ghost btn-sm danger" onClick={() => confirm("Musiqani o'chirasizmi?") && del.mutate(current.id)}>
            O'chirish
          </button>
        )}
      </div>
      {up.isError && <p className="error-text small">{(up.error as Error).message}</p>}
      <span className="muted small">AAC/M4A, MP3, OGG yoki WAV, 30 MB gacha. Musiqa montaj uzunligiga qirqiladi.</span>
      {current && (
        <div className="music-row">
          <audio src={current.url} controls preload="none" />
          <span className="muted small">
            {current.format}/{current.codec} · {formatBytes(current.size)}
          </span>
        </div>
      )}
    </div>
  );
}

function JobCard({ job, canEdit }: { job: Job; canEdit: boolean }) {
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["jobs"] });
    qc.invalidateQueries({ queryKey: ["clips"] });
  };
  const del = useMutation({ mutationFn: () => deleteJob(job.id), onSuccess: refresh });
  const share = useMutation({ mutationFn: (v: boolean) => patchJob(job.id, { shared: v }), onSuccess: refresh });
  const pct = Math.round(job.progress * 100);
  const clip = job.output_clip;
  return (
    <article className="panel job-card" data-testid="job-card">
      <div className="clip-title">
        <span className={`kind kind-${job.kind}`}>{JOB_KIND_LABEL[job.kind] ?? job.kind}</span>
        <span className="ellipsis">{job.title}</span>
      </div>
      <div className="muted small num">
        {job.segments_total} segment · {job.resolution} · {job.fps} FPS{job.orientation === "vertical" ? " · 9:16" : ""} · {formatDate(job.created_at)}
      </div>
      {clip?.file_url ? (
        <video src={clip.file_url} controls preload="metadata" playsInline />
      ) : (
        <div className={`clip-progress clip-status-${job.status}`}>
          <div className="clip-progress-row">
            <span className="clip-status">{JOB_STATUS_LABEL[job.status] ?? job.status}</span>
            {isJobActive(job.status) && <span className="num muted">{pct}%</span>}
          </div>
          {isJobActive(job.status) && (
            <div className="bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
              <div className="bar-fill" style={{ width: `${pct}%` }} />
            </div>
          )}
          <span className="muted small">
            Segmentlar: {job.segments_done}/{job.segments_total}
            {job.segments_failed ? `, xato: ${job.segments_failed}` : ""}
          </span>
        </div>
      )}
      {job.note && <span className="muted small">{job.note}</span>}
      {job.error && <span className="error-text small">{job.error}</span>}
      <div className="clip-actions">
        {clip?.file_url && (
          <a className="btn btn-sm" href={`${clip.file_url}?download=1`} download>
            Yuklab olish
          </a>
        )}
        {canEdit && job.status === "done" && (
          <label className="toggle small">
            <input type="checkbox" checked={job.shared} onChange={(e) => share.mutate(e.target.checked)} /> Do'stlarga ko'rsatish
          </label>
        )}
        {canEdit && !isJobActive(job.status) && (
          <button
            type="button"
            className="btn btn-sm btn-ghost danger"
            onClick={() => confirm("Vazifa va uning segment yozuvlari o'chirilsinmi? (Tayyor klip Kliplar'da qoladi)") && del.mutate()}
          >
            O'chirish
          </button>
        )}
      </div>
    </article>
  );
}

export function JobsList() {
  const me = useQuery({ queryKey: ["me"], queryFn: getMe });
  const q = useQuery({
    queryKey: ["jobs"],
    queryFn: () => listJobs(false),
    refetchInterval: (query) => (query.state.data?.some((j) => isJobActive(j.status)) ? 2000 : 15000),
  });
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data.length) return <p className="muted">Hali montaj yaratilmagan.</p>;
  return (
    <div className="job-list">
      {q.data.map((j) => (
        <JobCard key={j.id} job={j} canEdit={!!me.data && (me.data.is_admin || me.data.steamid === j.requested_by)} />
      ))}
    </div>
  );
}

export default function MontagePage() {
  const items = useBasket();
  const qc = useQueryClient();
  const [kind, setKind] = useState<JobKind>("montage");
  const [title, setTitle] = useState("");
  const [resolution, setResolution] = useState<Resolution>("1080p");
  const [fps, setFps] = useState<Fps>(60);
  const [orientation, setOrientation] = useState<Orientation>("vertical");
  const [framing, setFraming] = useState<Framing>("crop");
  const [transition, setTransition] = useState<Transition>("crossfade");
  const [xfade, setXfade] = useState(0.5);
  const [pre, setPre] = useState(3);
  const [post, setPost] = useState(1.5);
  const [merge, setMerge] = useState(true);
  const [musicId, setMusicId] = useState<number | null>(null);
  const [offset, setOffset] = useState(0);
  const [musicVol, setMusicVol] = useState(0.8);
  const [gameVol, setGameVol] = useState(0.7);
  const [duck, setDuck] = useState(true);
  const [fadeIn, setFadeIn] = useState(1);
  const [fadeOut, setFadeOut] = useState(2);
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [overIndex, setOverIndex] = useState<number | null>(null);

  useEffect(() => {
    document.title = "Montaj · csdemo";
    return () => {
      document.title = "csdemo";
    };
  }, []);
  // narezka = plain cuts without music by default
  useEffect(() => {
    if (kind === "narezka") setTransition("none");
  }, [kind]);

  const est = useMemo(() => estimateSeconds(items, pre, post, transition, xfade, merge), [items, pre, post, transition, xfade, merge]);
  const create = useMutation({
    mutationFn: () => {
      const body: JobIn = {
        kind,
        title,
        resolution,
        fps,
        orientation,
        framing,
        transition,
        transition_s: xfade,
        game_volume: gameVol,
        duck: musicId != null && duck,
        merge_overlaps: merge,
        music: musicId != null ? { music_id: musicId, offset_s: offset, volume: musicVol, fade_in_s: fadeIn, fade_out_s: fadeOut } : null,
        segments: buildSegments(items, pre, post),
      };
      return createJob(body);
    },
    onSuccess: () => {
      basket.clear();
      setTitle("");
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
  });

  return (
    <div className="page" data-testid="montage-page">
      <div className="page-head">
        <h1 className="page-title">Montaj</h1>
        <span className="muted">Kill-feed yoki o'yinchi profilidagi killarni belgilang, tartibini sudrab o'zgartiring va yozib oling.</span>
      </div>

      <div className="mt-layout">
        <section className="panel">
          <h2 className="section-title">
            Segmentlar <span className="count">{items.length}</span>
          </h2>
          <div className="mt-toolbar">
            <label className="muted small">
              Kill oldidan{" "}
              <input className="mini-select" type="number" min={0.5} max={15} step={0.5} value={pre} onChange={(e) => setPre(Number(e.target.value))} style={{ width: 64 }} /> s
            </label>
            <label className="muted small">
              keyin{" "}
              <input className="mini-select" type="number" min={0.5} max={10} step={0.5} value={post} onChange={(e) => setPost(Number(e.target.value))} style={{ width: 64 }} /> s
            </label>
            <label className="toggle small" title="Bir raunddagi yaqin killar bitta segmentga birlashtiriladi">
              <input type="checkbox" checked={merge} onChange={(e) => setMerge(e.target.checked)} /> Yaqin killarni birlashtirish
            </label>
            <span className="spacer" />
            <button type="button" className="btn btn-sm btn-ghost" disabled={items.length < 2} onClick={() => basket.sortChronological()}>
              Vaqt bo'yicha
            </button>
            <button type="button" className="btn btn-sm btn-ghost danger" disabled={!items.length} onClick={() => confirm("Tanlov tozalansinmi?") && basket.clear()}>
              Tozalash
            </button>
          </div>
          {items.length === 0 ? (
            <div className="drop-hint muted">
              Hali kill tanlanmagan. <Link to="/">O'yin</Link> sahifasidagi kill-feed'da yoki <Link to="/players">o'yinchi</Link>{" "}
              profilidagi «Killar» ro'yxatida katakchalarni belgilang.
            </div>
          ) : (
            <ol className="seg-list" onDragLeave={() => setOverIndex(null)}>
              {items.map((it, i) => (
                <SegmentRow
                  key={it.key}
                  item={it}
                  index={i}
                  total={items.length}
                  dragIndex={dragIndex}
                  overIndex={overIndex}
                  onDragStart={setDragIndex}
                  onDragOver={setOverIndex}
                  onDrop={(to) => {
                    if (dragIndex != null) basket.move(dragIndex, to);
                    setDragIndex(null);
                    setOverIndex(null);
                  }}
                  onDragEnd={() => {
                    setDragIndex(null);
                    setOverIndex(null);
                  }}
                />
              ))}
            </ol>
          )}
        </section>

        <section className="panel">
          <h2 className="section-title">Sozlamalar</h2>
          <form className="mt-form" onSubmit={(e) => e.preventDefault()}>
            <Chips name="kind" legend="Turi" value={kind} onChange={setKind} options={[
              { value: "montage", label: "Montaj", title: "Musiqa va o'tishlar bilan" },
              { value: "narezka", label: "Narezka", title: "Killar ketma-ket, oddiy kesmalar" },
            ]} />
            <label className="field">
              Nomi
              <input type="text" maxLength={128} placeholder="Masalan: Mirage ACE'lar" value={title} onChange={(e) => setTitle(e.target.value)} />
            </label>
            <Chips name="res" legend="Sifat" value={resolution} onChange={setResolution} options={(["720p", "1080p", "1440p"] as Resolution[]).map((r) => ({ value: r, label: r }))} />
            <Chips name="fps" legend="Kadr tezligi" value={fps} onChange={setFps} options={[{ value: 60 as Fps, label: "60 FPS" }, { value: 120 as Fps, label: "120 FPS" }]} />
            <Chips name="ori" legend="Format" value={orientation} onChange={setOrientation} options={[
              { value: "horizontal", label: "16:9" },
              { value: "vertical", label: "9:16 (Reels/Shorts)" },
            ]} />
            {orientation === "vertical" && (
              <Chips name="framing" legend="Vertikal kadr" value={framing} onChange={setFraming} options={[
                { value: "crop", label: "Nishon markazida + kill-feed", title: "Kadr nishon (ekran markazi) atrofida kesiladi, kill-feed yuqoriga qo'yiladi" },
                { value: "blur", label: "To'liq kadr, xira fon", title: "16:9 kadr to'liq, orqasida xiralashtirilgan fon" },
              ]} />
            )}
            <Chips name="tr" legend="O'tish" value={transition} onChange={setTransition} options={[
              { value: "none", label: "Oddiy kesma" },
              { value: "crossfade", label: "Crossfade" },
            ]} />
            {transition === "crossfade" && (
              <label className="field">
                Crossfade: {xfade.toFixed(1)} s
                <input type="range" min={0.2} max={1.5} step={0.1} value={xfade} onChange={(e) => setXfade(Number(e.target.value))} />
              </label>
            )}

            <fieldset className="opt-group" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <legend>Musiqa</legend>
              <MusicPicker musicId={musicId} setMusicId={setMusicId} />
              {musicId != null && (
                <>
                  <div className="row">
                    <label className="field">
                      Boshlanishi (s)
                      <input type="number" min={0} step={0.5} value={offset} onChange={(e) => setOffset(Number(e.target.value))} />
                    </label>
                    <label className="field">
                      Fade in / out (s)
                      <span className="music-row">
                        <input type="number" min={0} max={10} step={0.5} value={fadeIn} onChange={(e) => setFadeIn(Number(e.target.value))} style={{ width: 64 }} />
                        <input type="number" min={0} max={10} step={0.5} value={fadeOut} onChange={(e) => setFadeOut(Number(e.target.value))} style={{ width: 64 }} />
                      </span>
                    </label>
                  </div>
                  <label className="field">
                    Musiqa balandligi: {Math.round(musicVol * 100)}%
                    <input type="range" min={0} max={1.5} step={0.05} value={musicVol} onChange={(e) => setMusicVol(Number(e.target.value))} />
                  </label>
                  <label className="toggle small" title="O'yin ovozi baland bo'lganda musiqa pasayadi (ducking)">
                    <input type="checkbox" checked={duck} onChange={(e) => setDuck(e.target.checked)} /> O'q ovozida musiqani pasaytirish
                  </label>
                </>
              )}
              <label className="field">
                O'yin ovozi: {Math.round(gameVol * 100)}%
                <input type="range" min={0} max={1.5} step={0.05} value={gameVol} onChange={(e) => setGameVol(Number(e.target.value))} />
              </label>
            </fieldset>

            <div className="mt-summary">
              <span>
                {items.length} kill · ~{Math.round(est)} s
              </span>
              <span className="muted">
                {orientation === "vertical" ? "9:16" : "16:9"} {resolution} {fps}
              </span>
            </div>
            {create.isError && <p className="error-text">{(create.error as Error).message}</p>}
            {create.isSuccess && (
              <p className="small">
                ✅ Vazifa #{create.data.id} yaratildi. Tayyor bo'lgach <Link to="/clips">Kliplar</Link>ga qo'shiladi va Telegram'ga yuboriladi.
              </p>
            )}
            <button type="button" className="btn btn-primary" disabled={!items.length || create.isPending} onClick={() => create.mutate()} data-testid="montage-submit">
              {create.isPending ? "Yuborilmoqda…" : kind === "narezka" ? "Narezkani yozish" : "Montajni yozish"}
            </button>
          </form>
        </section>
      </div>

      <section>
        <h2 className="section-title">Vazifalar</h2>
        <JobsList />
      </section>
    </div>
  );
}
