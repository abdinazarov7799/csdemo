import type { ReactNode } from "react";
import type { MatchDetail } from "../../api/types";
import { DuelsMatrix } from "./DuelsMatrix";
import { HeatmapView } from "./HeatmapView";
import { MetricsPanel } from "./MetricsPanel";
import { ReplayViewer } from "./ReplayViewer";
import "./analytics.css";

export type MatchTab = "overview" | "replay" | "heatmap" | "duels" | "metrics";

const TABS: { key: MatchTab; label: string }[] = [
  { key: "overview", label: "Umumiy" },
  { key: "replay", label: "2D replay" },
  { key: "heatmap", label: "Issiqlik xaritasi" },
  { key: "duels", label: "Duellar" },
  { key: "metrics", label: "Metrikalar" },
];

/** Tab bar of the match page; "overview" renders the original page content (children). */
export function MatchTabs({
  match,
  tab,
  initialRound,
  onTab,
  children,
}: {
  match: MatchDetail;
  tab: MatchTab;
  initialRound: number | null;
  onTab: (t: MatchTab) => void;
  children: ReactNode;
}) {
  const active = TABS.some((t) => t.key === tab) ? tab : "overview";
  return (
    <>
      <nav className="match-tabs" role="tablist" aria-label="O'yin bo'limlari">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={active === t.key}
            className={`match-tab${active === t.key ? " active" : ""}`}
            onClick={() => onTab(t.key)}
            data-testid={`tab-${t.key}`}
          >
            {t.label}
          </button>
        ))}
      </nav>
      {active === "overview" ? (
        children
      ) : (
        <section className="panel tab-panel">
          {active === "replay" && <ReplayViewer match={match} initialRound={initialRound} />}
          {active === "heatmap" && <HeatmapView match={match} />}
          {active === "duels" && <DuelsMatrix match={match} />}
          {active === "metrics" && <MetricsPanel match={match} />}
        </section>
      )}
    </>
  );
}
