import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { USE_MOCKS } from "../api/client";
import { getMe } from "../api/clips";
import { ErrorState, Loading } from "../components/States";
import { formatDate } from "../lib/format";

// Admin-only system status: GET /api/health (details are returned to the admin only).

interface Check {
  ok: boolean;
  error?: string;
  latency_ms?: number;
  configured?: boolean;
}
interface DiskCheck extends Check {
  path?: string;
  free_gb?: number;
  total_gb?: number;
  used_pct?: number;
}
interface BackupCheck extends Check {
  last_at?: string | null;
  age_hours?: number;
  file?: string;
  size_mb?: number;
  count?: number;
}
export interface Health {
  ok: boolean;
  status: "ok" | "warn" | "fail";
  time?: string;
  checks: {
    db: Check;
    redis: Check;
    disk: Record<string, DiskCheck> | { ok: boolean };
    backup: BackupCheck;
  };
}

const MOCK_HEALTH: Health = {
  ok: true,
  status: "ok",
  checks: {
    db: { ok: true, latency_ms: 1.2 },
    redis: { ok: true, configured: true, latency_ms: 0.4 },
    disk: {
      data: { ok: true, path: "/data", free_gb: 610, total_gb: 931, used_pct: 34 },
      archive: { ok: true, path: "/archive", free_gb: 1520, total_gb: 1863, used_pct: 18 },
      clips: { ok: true, path: "/clips", free_gb: 1520, total_gb: 1863, used_pct: 18 },
    },
    backup: { ok: true, configured: true, last_at: new Date().toISOString(), age_hours: 3, file: "csdemo_mock.dump", size_mb: 12, count: 14 },
  },
};

async function getHealth(): Promise<Health> {
  if (USE_MOCKS) return MOCK_HEALTH;
  const res = await fetch("/api/health", { headers: { Accept: "application/json" } });
  // 503 still carries the JSON body (database or Redis down).
  return (await res.json()) as Health;
}

const DISK_LABEL: Record<string, string> = {
  data: "Ma'lumotlar (NVMe)",
  archive: "Demo arxivi",
  clips: "Kliplar",
  backup: "Zaxira nusxalar",
};

function Badge({ ok, warn }: { ok: boolean; warn?: boolean }) {
  if (ok) return <span className="status status-ok">Yaxshi</span>;
  return <span className={`status ${warn ? "status-wait" : "status-fail"}`}>{warn ? "Diqqat" : "Xato"}</span>;
}

/** Nav link, rendered only for the admin. */
export function AdminLink() {
  const me = useQuery({ queryKey: ["me"], queryFn: getMe, staleTime: 60_000, retry: false });
  if (!me.data?.is_admin) return null;
  return <Link to="/admin">Holat</Link>;
}

export default function AdminPage() {
  const me = useQuery({ queryKey: ["me"], queryFn: getMe, staleTime: 60_000, retry: false });
  const health = useQuery({
    queryKey: ["health"],
    queryFn: getHealth,
    enabled: !!me.data?.is_admin,
    refetchInterval: 30_000,
  });

  if (me.isLoading) return <Loading />;
  if (!me.data?.is_admin) {
    return (
      <section className="panel">
        <h1>Tizim holati</h1>
        <p className="muted">Bu sahifa faqat administrator uchun.</p>
      </section>
    );
  }
  if (health.isLoading) return <Loading />;
  if (health.error || !health.data) return <ErrorState error={health.error} onRetry={() => health.refetch()} />;
  const h = health.data;
  const disks = h.checks.disk as Record<string, DiskCheck>;
  const b = h.checks.backup;

  return (
    <section className="panel" data-testid="admin-health">
      <h1>
        Tizim holati{" "}
        <span className={`status ${h.status === "ok" ? "status-ok" : h.status === "warn" ? "status-wait" : "status-fail"}`}>
          {h.status === "ok" ? "Hammasi joyida" : h.status === "warn" ? "Diqqat talab" : "Nosozlik"}
        </span>
      </h1>
      <table className="table">
        <tbody>
          <tr>
            <td>Ma'lumotlar bazasi (Postgres)</td>
            <td><Badge ok={h.checks.db.ok} /></td>
            <td className="muted small">{h.checks.db.ok ? `${h.checks.db.latency_ms} ms` : h.checks.db.error}</td>
          </tr>
          <tr>
            <td>Navbat (Redis)</td>
            <td><Badge ok={h.checks.redis.ok} /></td>
            <td className="muted small">
              {h.checks.redis.configured === false ? "sozlanmagan" : h.checks.redis.ok ? `${h.checks.redis.latency_ms} ms` : h.checks.redis.error}
            </td>
          </tr>
          {Object.entries(disks).map(([k, d]) => (
            <tr key={k}>
              <td>Disk: {DISK_LABEL[k] ?? k}</td>
              <td><Badge ok={d.ok} warn /></td>
              <td className="muted small num">
                {d.error ?? `${d.free_gb} GB bo'sh / ${d.total_gb} GB (${d.path})`}
              </td>
            </tr>
          ))}
          <tr>
            <td>Oxirgi zaxira nusxa (pg_dump)</td>
            <td><Badge ok={b.ok} warn /></td>
            <td className="muted small">
              {b.configured === false
                ? "sozlanmagan (CSDEMO_BACKUP_DIR)"
                : b.last_at
                  ? `${formatDate(b.last_at)} · ${b.age_hours} soat oldin · ${b.size_mb} MB · jami ${b.count} ta`
                  : "hali zaxira nusxa yo'q"}
            </td>
          </tr>
        </tbody>
      </table>
      {h.time && <p className="muted small">Tekshirildi: {formatDate(h.time)} · har 30 soniyada yangilanadi</p>}
    </section>
  );
}
