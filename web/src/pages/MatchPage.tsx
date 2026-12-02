import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { getMatch, isPending } from "../api/client";
import { clipStatusLabel, getClipInfo, isClipActive } from "../api/clips";
import { ClipDialog } from "../components/ClipDialog";
import type { Highlight } from "../api/types";
import { Highlights } from "../components/Highlights";
import { KillFeed } from "../components/KillFeed";
import { RoundClipBox } from "../components/montage/RoundClipBox";
import { RoundTimeline } from "../components/RoundTimeline";
import { Scoreboard } from "../components/Scoreboard";
import { ErrorState, Loading, NotFound, isNotFound } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { MatchTabs, type MatchTab } from "../components/analytics/MatchTabs";
import { mapName, normalizePercents } from "../lib/format";

export default function MatchPage() {
  const { id: idParam } = useParams();
  const id = Number(idParam);
  const valid = Number.isInteger(id) && id > 0;
  const [params, setParams] = useSearchParams();
  const feedRef = useRef<HTMLElement>(null);

  const q = useQuery({
    queryKey: ["match", id],
    queryFn: ({ signal }) => getMatch(id, signal),
    enabled: valid,
    retry: (n, e) => !isNotFound(e) && n < 2,
    refetchInterval: (query) => (query.state.data && isPending(query.state.data.status) ? 2000 : false),
  });

  const parsed = q.data?.status === "parsed";
  const clipInfo = useQuery({
    queryKey: ["clip-info", id],
    queryFn: () => getClipInfo(id),
    enabled: valid && parsed,
    refetchInterval: (query) => (query.state.data?.clips.some((c) => isClipActive(c.status)) ? 2000 : false),
  });
  const [recording, setRecording] = useState<Highlight | null>(null);
  const clipStatus = useMemo(() => {
    const out: Record<number, string> = {};
    for (const c of [...(clipInfo.data?.clips ?? [])].reverse()) {
      if (c.highlight_id == null) continue;
      out[c.highlight_id] =
        c.status === "recording" || c.status === "encoding" ? `${Math.round(c.progress * 100)}%` : clipStatusLabel(c.status);
    }
    return out;
  }, [clipInfo.data]);
  const recordDisabled = !clipInfo.data
    ? "Yuklanmoqda…"
    : !clipInfo.data.demo_available
      ? "Demo arxivda yo'q — klip yozib bo'lmaydi"
      : null;

  const tab = (params.get("tab") ?? "overview") as MatchTab;
  const selectedRound = params.get("round") ? Number(params.get("round")) : null;
  const hlParam = params.get("hl") ? Number(params.get("hl")) : null;
  const match = q.data;
  const players = useMemo(() => (match ? normalizePercents(match.players) : []), [match]);
  const activeHl = match?.highlights.find((h) => h.id === hlParam) ?? null;
  const round = match?.rounds.find((r) => r.number === selectedRound) ?? null;

  useEffect(() => {
    if (match) document.title = `${mapName(match.map)} · csdemo`;
    return () => {
      document.title = "csdemo";
    };
  }, [match]);

  const scrollToFeed = () =>
    requestAnimationFrame(() => feedRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));

  const selectRound = (n: number) => {
    setParams({ round: String(n) }, { replace: true });
  };
  const pickHighlight = (h: Highlight) => {
    setParams({ round: String(h.round), hl: String(h.id) }, { replace: true });
    scrollToFeed();
  };

  if (!valid) return <NotFound what="O'yin" />;
  if (q.isPending) return <Loading label="O'yin yuklanmoqda…" />;
  if (q.isError) return isNotFound(q.error) ? <NotFound what="O'yin" /> : <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!match) return null;

  if (match.status !== "parsed") {
    return (
      <div className="page">
        <Link to="/" className="back-link">← O'yinlar</Link>
        <section className="panel state">
          <h1 className="page-title">{mapName(match.map)}</h1>
          <StatusBadge status={match.status} />
          {match.status === "failed" ? (
            <p className="error-text">{match.error || "Demo faylini tahlil qilib bo'lmadi"}</p>
          ) : (
            <p className="muted">Demo tahlil qilinmoqda. Sahifa avtomatik yangilanadi.</p>
          )}
        </section>
      </div>
    );
  }

  const [t1, t2] = [match.teams.find((t) => t.key === "team1"), match.teams.find((t) => t.key === "team2")];

  return (
    <div className="page">
      <Link to="/" className="back-link">← O'yinlar</Link>

      <header className={`match-header panel map-bg map-${match.map}`}>
        <div className="mh-map">
          <span className="mh-map-name">{mapName(match.map)}</span>
          <span className="muted">{match.rounds_total} raund</span>
        </div>
        <div className="mh-score">
          <span className={`mh-team mh-team1 side-text-${t1?.start_side === "CT" ? "ct" : "t"}`}>
            <span className="ellipsis">{t1?.name}</span>
          </span>
          <span className="mh-nums num">
            <span className={(t1?.score ?? 0) > (t2?.score ?? 0) ? "win" : "loss"}>{t1?.score}</span>
            <span className="muted">:</span>
            <span className={(t2?.score ?? 0) > (t1?.score ?? 0) ? "win" : "loss"}>{t2?.score}</span>
          </span>
          <span className={`mh-team mh-team2 side-text-${t2?.start_side === "CT" ? "ct" : "t"}`}>
            <span className="ellipsis">{t2?.name}</span>
          </span>
        </div>
      </header>

      <MatchTabs
        match={match}
        tab={tab}
        initialRound={params.get("rr") ? Number(params.get("rr")) : null}
        onTab={(t) => setParams(t === "overview" ? {} : { tab: t }, { replace: true })}
      >
        <section className="panel">
          <h2 className="section-title">Natijalar jadvali</h2>
          <Scoreboard teams={match.teams} players={players} />
        </section>

        <section className="panel">
          <h2 className="section-title">Raundlar</h2>
          <RoundTimeline match={match} selected={selectedRound} onSelect={selectRound} />
        </section>

        <div className="match-columns">
          <section className="panel" ref={feedRef} id="killfeed">
            <h2 className="section-title">Kill-feed</h2>
            {round ? (
              <KillFeed
                match={match}
                round={round}
                focusSteamid={activeHl && activeHl.round === round.number ? activeHl.steamid : null}
                onStep={(d) => selectRound(round.number + d)}
              />
            ) : (
              <div className="state">
                <span className="muted">Kill-feed'ni ko'rish uchun yuqoridagi raundni tanlang</span>
              </div>
            )}
            {round && <RoundClipBox match={match} round={round} disabledReason={recordDisabled} />}
          </section>
          <section className="panel">
            <h2 className="section-title">
              Highlight'lar <span className="count">{match.highlights.length}</span>
            </h2>
            <Highlights
              items={match.highlights}
              activeId={activeHl?.id ?? null}
              onPick={pickHighlight}
              onRecord={setRecording}
              recordDisabledReason={recordDisabled}
              clipStatus={clipStatus}
            />
            {recording && <ClipDialog highlight={recording} onClose={() => setRecording(null)} />}
          </section>
        </div>
      </MatchTabs>
    </div>
  );
}
