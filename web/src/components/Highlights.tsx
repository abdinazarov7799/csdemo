import type { Highlight } from "../api/types";
import { kindLabel } from "../lib/format";

/** Hide details that only repeat the badge (backend sends "3k"/"4k"/"ace" for multi-kills). */
function describe(h: Highlight): string | null {
  const d = h.detail?.trim();
  if (!d || d.toLowerCase() === h.kind.toLowerCase()) return null;
  const alive = /^(\d+) T alive$/i.exec(d);
  if (alive) return `${alive[1]} T tirik`;
  return d;
}
import { CameraIcon } from "./Icons";

export function Highlights({ items, activeId, onPick, onRecord, recordDisabledReason, clipStatus }: {
  items: Highlight[];
  activeId: number | null;
  onPick: (h: Highlight) => void;
  /** Phase 2: opens the clip dialog. Without it the button stays disabled. */
  onRecord?: (h: Highlight) => void;
  recordDisabledReason?: string | null;
  /** Short status of the latest clip per highlight id (e.g. "Tayyor", "45%"). */
  clipStatus?: Record<number, string>;
}) {
  if (items.length === 0) {
    return (
      <div className="state">
        <span className="muted">Bu o'yinda highlight topilmadi</span>
      </div>
    );
  }
  const sorted = [...items].sort((a, b) => a.round - b.round || a.start_tick - b.start_tick);
  return (
    <ul className="hl-list" data-testid="highlights">
      {sorted.map((h) => (
        <li key={h.id} className={`hl-item${activeId === h.id ? " active" : ""}`}>
          <button type="button" className="hl-main" onClick={() => onPick(h)} title={`Raund ${h.round} kill-feed'ini ochish`}>
            <span className={`kind kind-${h.kind}`}>{kindLabel(h.kind)}</span>
            <span className="hl-text">
              <span className="hl-player ellipsis">{h.player_name}</span>
              <span className="hl-sub muted">
                Raund {h.round}
                {describe(h) ? ` · ${describe(h)}` : ""}
                {h.kind !== "3k" && h.kind !== "4k" && h.kind !== "ace" && h.kills > 0 ? ` · ${h.kills} kill` : ""}
              </span>
            </span>
          </button>
          {onRecord && !recordDisabledReason ? (
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => onRecord(h)} title="Videoga yozish">
              <CameraIcon width={13} height={13} /> {clipStatus?.[h.id] ?? "Klip yozish"}
            </button>
          ) : (
            <span className="tooltip-host" data-tooltip={recordDisabledReason || "2-bosqichda"} title={recordDisabledReason || "2-bosqichda"}>
              <button type="button" className="btn btn-sm btn-ghost" disabled aria-disabled="true">
                <CameraIcon width={13} height={13} /> Klip yozish
              </button>
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}
