// Pure helpers (no Steam dependency) so they can be unit-tested.

const DICTIONARY = 'ABCDEFGHJKLMNOPQRSTUVWXYZabcdefhijkmnopqrstuvwxyz23456789';
const SHARE_CODE_RE = new RegExp(`^CSGO(-[${DICTIONARY}]{5}){5}$`);
const DEMO_URL_RE = /^https?:\/\/replay\d+\.valve\.net\/730\/\d+_\d+\.dem\.bz2$/;

/** Decode a CSGO-xxxxx-... share code into { matchId, outcomeId, token } (strings / number). */
export function decodeShareCode(code) {
  if (typeof code !== 'string' || !SHARE_CODE_RE.test(code)) {
    throw new Error('invalid share code');
  }
  const chars = code.slice(5).replace(/-/g, '');
  let big = 0n;
  for (const ch of [...chars].reverse()) {
    big = big * 57n + BigInt(DICTIONARY.indexOf(ch));
  }
  const hex = big.toString(16).padStart(36, '0');
  const bytes = hex.match(/../g).map((h) => parseInt(h, 16));
  const le = (arr) => arr.reduceRight((acc, b) => (acc << 8n) | BigInt(b), 0n);
  return {
    matchId: le(bytes.slice(0, 8)).toString(),
    outcomeId: le(bytes.slice(8, 16)).toString(),
    token: Number(le(bytes.slice(16, 18))),
  };
}

/**
 * Turn a CDataGCCStrike15_v2_MatchInfo (as decoded by node-globaloffensive, longs as strings)
 * into the small JSON the csdemo API consumes.
 *
 * The demo URL lives in the `map` field of the last roundstatsall entry
 * (http://replay<N>.valve.net/730/<matchid>_<reservationid>.dem.bz2).
 * Game type is a heuristic borrowed from claabs/cs-demo-downloader:
 * <= 4 players -> wingman; b_switched_teams -> premier; otherwise competitive.
 */
export function summarizeMatch(match, shareCode) {
  const rounds = Array.isArray(match?.roundstatsall) ? match.roundstatsall : [];
  const last = rounds.at(-1) ?? match?.roundstats_legacy ?? {};
  const first = rounds[0] ?? last;
  const players = (first?.reservation?.account_ids ?? []).filter((id) => Number(id) !== 0);
  let gameType = 'unknown';
  if (players.length > 0 && players.length <= 4) gameType = 'wingman';
  else if (first?.b_switched_teams) gameType = 'premier';
  else if (players.length > 0) gameType = 'competitive';
  const url = typeof last?.map === 'string' && DEMO_URL_RE.test(last.map) ? last.map : null;
  return {
    share_code: shareCode,
    match_id: match?.matchid != null ? String(match.matchid) : null,
    match_time: match?.matchtime ? Number(match.matchtime) : null,
    demo_url: url,
    game_type: gameType,
    team_scores: Array.isArray(last?.team_scores) ? last.team_scores.map(Number) : null,
    match_duration: last?.match_duration != null ? Number(last.match_duration) : null,
    reservation_id: last?.reservationid != null ? String(last.reservationid) : null,
    player_count: players.length,
  };
}
