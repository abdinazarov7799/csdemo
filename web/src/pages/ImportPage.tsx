import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  checkSteamNow,
  createToken,
  deleteToken,
  getSteamGcStatus,
  getSteamImport,
  importShareCode,
  importUrl,
  listImports,
  listTokens,
  putSteamImport,
  type ApiToken,
  type ImportJob,
} from "../api/imports";
import { ErrorState, Loading } from "../components/States";
import { formatDate } from "../lib/format";
import "./import.css";

const AUTH_CODE_HELP = "https://help.steampowered.com/en/wizard/HelpWithGameIssue/?appid=730&issueid=128";

const JOB_STATUS: Record<string, string> = {
  pending: "Navbatda",
  resolving: "Steam'dan so'ralmoqda",
  downloading: "Yuklab olinmoqda",
  queued: "Tahlilga yuborildi",
  failed: "Xatolik",
};
const SOURCE: Record<string, string> = {
  steam: "Steam (avto)",
  sharecode: "Share code",
  faceit: "FACEIT",
  url: "Havola",
};
const GC_STATE: Record<string, string> = {
  not_configured: "sozlanmagan (bot akkaunt yo'q)",
  idle: "tayyor (kutmoqda)",
  connecting: "ulanmoqda…",
  ready: "ulangan",
  steam_guard_required: "Steam Guard kodi kerak",
  error: "xatolik",
  unreachable: "ishlamayapti",
};

const activeJob = (j: ImportJob) => ["pending", "resolving", "downloading"].includes(j.status);
const mb = (b: number | null) => (b ? `${(b / 1024 ** 2).toFixed(1)} MB` : "");

function JobBadge({ status }: { status: string }) {
  const cls = status === "queued" ? "ok" : status === "failed" ? "fail" : "wait";
  return (
    <span className={`status status-${cls}`}>
      {cls === "wait" && <span className="spinner spinner-sm" aria-hidden />}
      {JOB_STATUS[status] ?? status}
    </span>
  );
}

function SteamSection() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["steam-import"], queryFn: getSteamImport, refetchInterval: 15000 });
  const gc = useQuery({ queryKey: ["steam-gc"], queryFn: getSteamGcStatus, refetchInterval: 30000 });
  const [steamid, setSteamid] = useState("");
  const [authCode, setAuthCode] = useState("");
  const [shareCode, setShareCode] = useState("");
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    if (q.data) {
      setSteamid(q.data.steamid ?? "");
      setShareCode(q.data.last_share_code ?? "");
    }
  }, [q.data]);

  const save = useMutation({
    mutationFn: () =>
      putSteamImport({
        steamid: steamid.trim(),
        share_code: shareCode.trim(),
        ...(authCode.trim() ? { auth_code: authCode.trim() } : {}),
      }),
    onSuccess: (d) => {
      qc.setQueryData(["steam-import"], d);
      setAuthCode("");
      setMsg("Saqlandi");
    },
    onError: (e: Error) => setMsg(e.message),
  });
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => putSteamImport({ enabled }),
    onSuccess: (d) => qc.setQueryData(["steam-import"], d),
  });
  const check = useMutation({
    mutationFn: checkSteamNow,
    onSuccess: () => {
      setMsg("Tekshiruv boshlandi — yangi o'yinlar quyidagi tarixda paydo bo'ladi");
      setTimeout(() => {
        qc.invalidateQueries({ queryKey: ["imports"] });
        qc.invalidateQueries({ queryKey: ["steam-import"] });
      }, 1500);
    },
    onError: (e: Error) => setMsg(e.message),
  });

  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const s = q.data;
  const ready = s.steamid && s.auth_code_set && s.last_share_code;

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    setMsg(null);
    save.mutate();
  };

  return (
    <section className="panel import-section">
      <h2 className="section-title">Steam Premier / Matchmaking — avtomatik import</h2>
      <p className="muted">
        Server har {s.poll_minutes > 0 ? `${s.poll_minutes} daqiqada` : "— (o'chirilgan)"} yangi o'yinlaringizni
        tekshiradi, demoni Valve serveridan darhol yuklab oladi va tahlil qiladi.
      </p>
      {(!s.server.steam_web_api_key || !s.server.secret_key) && (
        <p className="import-warn">
          Server sozlanmagan: {!s.server.steam_web_api_key && "STEAM_WEB_API_KEY "}
          {!s.server.secret_key && "CSDEMO_SECRET_KEY "}— .env faylini to'ldiring.
        </p>
      )}
      {gc.data && (
        <p className="muted small">
          Steam bot (steam-gc): <strong>{GC_STATE[gc.data.state] ?? gc.data.state}</strong>
          {gc.data.error ? ` — ${gc.data.error}` : ""}
        </p>
      )}

      <ol className="import-steps">
        <li>
          <a href={AUTH_CODE_HELP} target="_blank" rel="noreferrer">
            Steam yordam sahifasini
          </a>{" "}
          oching → <em>"Access to Your Match History"</em> bo'limida <em>"Create Authentication Code"</em> tugmasini
          bosing. Chiqqan <code>XXXX-XXXXX-XXXX</code> ko'rinishidagi kod — <strong>autentifikatsiya kodi</strong>.
        </li>
        <li>
          Shu sahifaning pastida <em>"Your most recently completed match token"</em> — oxirgi o'yiningiz kodi (
          <code>CSGO-xxxxx-…</code>). Uni ham nusxalang. (Yoki CS2 ichida: Tomosha qilish → O'yinlaringiz → o'yin →
          "Copy share link".)
        </li>
        <li>
          SteamID64 — profilingiz raqami (<code>7656119…</code>, 17 ta raqam). Uni{" "}
          <a href="https://steamid.io/" target="_blank" rel="noreferrer">
            steamid.io
          </a>{" "}
          dan topish mumkin.
        </li>
      </ol>

      <form className="import-form" onSubmit={onSubmit}>
        <label>
          <span>SteamID64</span>
          <input value={steamid} onChange={(e) => setSteamid(e.target.value)} placeholder="76561198…" inputMode="numeric" />
        </label>
        <label>
          <span>Autentifikatsiya kodi</span>
          <input
            value={authCode}
            onChange={(e) => setAuthCode(e.target.value)}
            placeholder={s.auth_code_set ? `saqlangan: ${s.auth_code_hint}` : "XXXX-XXXXX-XXXX"}
            autoComplete="off"
          />
        </label>
        <label className="wide">
          <span>Oxirgi ma'lum share code</span>
          <input value={shareCode} onChange={(e) => setShareCode(e.target.value)} placeholder="CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx" />
        </label>
        <div className="import-actions wide">
          <button className="btn btn-primary" type="submit" disabled={save.isPending}>
            Saqlash
          </button>
          <button className="btn" type="button" disabled={!ready || check.isPending} onClick={() => check.mutate()}>
            Hozir tekshirish
          </button>
          <label className="import-toggle">
            <input type="checkbox" checked={s.enabled} onChange={(e) => toggle.mutate(e.target.checked)} />
            Avtomatik tekshirish yoqilgan
          </label>
        </div>
      </form>
      {msg && <p className="muted small">{msg}</p>}
      <p className="muted small">
        Oxirgi tekshiruv: {formatDate(s.last_checked_at)}
        {s.last_error && <span className="error-text"> — {s.last_error}</span>}
      </p>
    </section>
  );
}

function QuickImport() {
  const qc = useQueryClient();
  const [code, setCode] = useState("");
  const [url, setUrl] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const done = (r: { created: boolean }) => {
    setMsg(r.created ? "Import boshlandi" : "Bu o'yin allaqachon import qilingan");
    qc.invalidateQueries({ queryKey: ["imports"] });
  };
  const byCode = useMutation({ mutationFn: () => importShareCode(code.trim()), onSuccess: (r) => (setCode(""), done(r)), onError: (e: Error) => setMsg(e.message) });
  const byUrl = useMutation({ mutationFn: () => importUrl(url.trim()), onSuccess: (r) => (setUrl(""), done(r)), onError: (e: Error) => setMsg(e.message) });

  return (
    <section className="panel import-section">
      <h2 className="section-title">Bitta o'yinni import qilish</h2>
      <form className="import-inline" onSubmit={(e) => (e.preventDefault(), code.trim() && byCode.mutate())}>
        <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Share code: CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx" />
        <button className="btn btn-primary" disabled={!code.trim() || byCode.isPending}>
          Import
        </button>
      </form>
      <form className="import-inline" onSubmit={(e) => (e.preventDefault(), url.trim() && byUrl.mutate())}>
        <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="Demo havolasi (Valve replay… .dem.bz2 yoki FACEIT)" />
        <button className="btn" disabled={!url.trim() || byUrl.isPending}>
          Havoladan import
        </button>
      </form>
      <p className="muted small">
        Faqat Valve (replayNNN.valve.net) va FACEIT demo serverlari havolalari qabul qilinadi.
      </p>
      {msg && <p className="muted small">{msg}</p>}
    </section>
  );
}

function FaceitSection() {
  const qc = useQueryClient();
  const tokens = useQuery({ queryKey: ["tokens"], queryFn: listTokens });
  const [fresh, setFresh] = useState<ApiToken | null>(null);
  const create = useMutation({
    mutationFn: () => createToken("brauzer kengaytmasi"),
    onSuccess: (t) => {
      setFresh(t);
      qc.invalidateQueries({ queryKey: ["tokens"] });
    },
  });
  const del = useMutation({
    mutationFn: (id: number) => deleteToken(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["tokens"] }),
  });

  return (
    <section className="panel import-section">
      <h2 className="section-title">FACEIT — brauzer kengaytmasi</h2>
      <ol className="import-steps">
        <li>
          Chrome/Edge'da <code>chrome://extensions</code> → "Developer mode" → "Load unpacked" → loyihadagi{" "}
          <code>extension/</code> papkasini tanlang.
        </li>
        <li>Quyida token yarating va uni kengaytma sozlamalariga server manzili bilan birga kiriting.</li>
        <li>
          FACEIT o'yin sahifasida <strong>"csdemo'ga import"</strong> tugmasini bosing — demo serverga o'zi yuboriladi.
        </li>
      </ol>
      <button className="btn btn-primary" onClick={() => create.mutate()} disabled={create.isPending}>
        Yangi token yaratish
      </button>
      {fresh?.token && (
        <div className="token-box">
          <span className="muted small">Tokenni hozir nusxalang — u boshqa ko'rsatilmaydi:</span>
          <code className="token">{fresh.token}</code>
          <span className="muted small">Server manzili: {window.location.origin}</span>
        </div>
      )}
      {tokens.data && tokens.data.length > 0 && (
        <div className="table-wrap import-tokens">
        <table className="table">
          <thead>
            <tr>
              <th>Token</th>
              <th>Yaratilgan</th>
              <th>Oxirgi ishlatilgan</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {tokens.data.map((t) => (
              <tr key={t.id}>
                <td>
                  <code>{t.prefix}…</code> <span className="muted">{t.name}</span>
                </td>
                <td>{formatDate(t.created_at)}</td>
                <td>{formatDate(t.last_used_at)}</td>
                <td className="r">
                  <button className="btn btn-sm btn-ghost" onClick={() => del.mutate(t.id)}>
                    O'chirish
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </section>
  );
}

function History() {
  const q = useQuery({
    queryKey: ["imports"],
    queryFn: listImports,
    refetchInterval: (query) => (query.state.data?.some(activeJob) ? 2000 : 15000),
  });
  return (
    <section className="panel import-section">
      <h2 className="section-title">Import tarixi</h2>
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.length === 0 ? (
        <p className="muted">Hali import bo'lmagan.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Vaqt</th>
                <th>Manba</th>
                <th>O'yin</th>
                <th>Holat</th>
              </tr>
            </thead>
            <tbody>
              {q.data.map((j) => (
                <tr key={j.id}>
                  <td>{formatDate(j.created_at)}</td>
                  <td>{SOURCE[j.source] ?? j.source}</td>
                  <td className="import-what">
                    <span className="mono">{j.share_code ?? j.external_id ?? j.url ?? "—"}</span>
                    {j.meta?.game_type && <span className="muted"> · {j.meta.game_type}</span>}
                    {j.status === "downloading" && <span className="muted"> · {mb(j.bytes_downloaded)}</span>}
                    {j.error && <div className="error-text small">{j.error}</div>}
                  </td>
                  <td>
                    {j.match_id ? (
                      <Link to={`/matches/${j.match_id}`}>
                        <JobBadge status={j.status} />
                      </Link>
                    ) : (
                      <JobBadge status={j.status} />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default function ImportPage() {
  return (
    <div className="page">
      <h1 className="page-title">Import</h1>
      <SteamSection />
      <QuickImport />
      <FaceitSection />
      <History />
    </div>
  );
}
