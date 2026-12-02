import { isPending } from "../api/client";
import { statusLabel } from "../lib/format";

export function StatusBadge({ status }: { status: string }) {
  const cls = status === "parsed" ? "ok" : status === "failed" ? "fail" : "wait";
  return (
    <span className={`status status-${cls}`}>
      {isPending(status) && <span className="spinner spinner-sm" aria-hidden />}
      {statusLabel(status)}
    </span>
  );
}
