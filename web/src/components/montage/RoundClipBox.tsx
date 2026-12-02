import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import type { MatchDetail, Round } from "../../api/types";
import { DEFAULT_EFFECTS, createRoundJob } from "../../api/montage";
import "./montage.css";

/** "Full round" clip: the selected round from one player's POV (freeze-time end to round end). */
export function RoundClipBox({ match, round, disabledReason }: { match: MatchDetail; round: Round; disabledReason: string | null }) {
  const qc = useQueryClient();
  const [steamid, setSteamid] = useState(match.players[0]?.steamid ?? "");
  const [vertical, setVertical] = useState(false);
  const create = useMutation({
    mutationFn: () =>
      createRoundJob({
        match_id: match.id,
        round: round.number,
        steamid,
        resolution: "1080p",
        fps: 60,
        orientation: vertical ? "vertical" : "horizontal",
        framing: "crop",
        effects: { ...DEFAULT_EFFECTS },
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["jobs"] }),
  });
  return (
    <div className="round-box" data-testid="round-box">
      <span className="muted small">To'liq raund {round.number}:</span>
      <select className="mini-select" aria-label="O'yinchi" value={steamid} onChange={(e) => setSteamid(e.target.value)}>
        {match.players.map((p) => (
          <option key={p.steamid} value={p.steamid}>
            {p.name}
          </option>
        ))}
      </select>
      <label className="toggle small">
        <input type="checkbox" checked={vertical} onChange={(e) => setVertical(e.target.checked)} /> 9:16
      </label>
      <button
        type="button"
        className="btn btn-sm"
        disabled={!!disabledReason || !steamid || create.isPending}
        title={disabledReason ?? undefined}
        onClick={() => create.mutate()}
      >
        {create.isPending ? "Yuborilmoqda…" : "Raundni yozish"}
      </button>
      {create.isSuccess && (
        <span className="small">
          ✅ Navbatga qo'yildi — <Link to="/montage">Montaj</Link> sahifasida kuzating
        </span>
      )}
      {create.isError && <span className="error-text small">{(create.error as Error).message}</span>}
    </div>
  );
}
