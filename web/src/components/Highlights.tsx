import type { Highlight } from "../api/types";
import { kindLabel } from "../lib/format";
import { CameraIcon } from "./Icons";

export function Highlights({ items, activeId, onPick }: {
  items: Highlight[];
  activeId: number | null;
  onPick: (h: Highlight) => void;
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
                {h.detail ? ` · ${h.detail}` : ""}
                {h.kind !== "3k" && h.kind !== "4k" && h.kind !== "ace" && h.kills > 0 ? ` · ${h.kills} kill` : ""}
              </span>
            </span>
          </button>
          <span className="tooltip-host" data-tooltip="2-bosqichda" title="2-bosqichda">
            <button type="button" className="btn btn-sm btn-ghost" disabled aria-disabled="true">
              <CameraIcon width={13} height={13} /> Klip yozish
            </button>
          </span>
        </li>
      ))}
    </ul>
  );
}
