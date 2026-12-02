import type { HighlightKind, MatchDetail, Player, Round, Side, TeamKey } from "../api/types";

export function mapName(map: string): string {
  if (!map) return "Noma'lum xarita";
  const base = map.replace(/^(de|cs|ar|dz)_/, "");
  return base.charAt(0).toUpperCase() + base.slice(1);
}

const pad = (n: number) => String(n).padStart(2, "0");

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()}, ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatDuration(s: number): string {
  if (!s || s <= 0) return "—";
  const m = Math.round(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)} soat ${m % 60} daq` : `${m} daq`;
}

export function formatClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${pad(s % 60)}`;
}

export const STATUS_LABEL: Record<string, string> = {
  queued: "Navbatda",
  parsing: "Tahlil qilinmoqda",
  processing: "Tahlil qilinmoqda",
  parsed: "Tayyor",
  failed: "Xato",
};
export const statusLabel = (s: string) => STATUS_LABEL[s] ?? s;

export const REASON_LABEL: Record<string, string> = {
  t_killed: "T jamoasi yo'q qilindi",
  ct_killed: "CT jamoasi yo'q qilindi",
  bomb_exploded: "Bomba portladi",
  bomb_defused: "Bomba zararsizlantirildi",
  time_ran_out: "Vaqt tugadi",
};
export const reasonLabel = (r: string) => REASON_LABEL[r] ?? r.replace(/_/g, " ");

export const KIND_LABEL: Record<string, string> = {
  ace: "ACE",
  "4k": "4K",
  "3k": "3K",
  clutch: "Clutch",
  ninja_defuse: "Ninja defuse",
  montage: "Montaj",
  narezka: "Narezka",
  round: "Raund",
};
export const kindLabel = (k: HighlightKind) => KIND_LABEL[k] ?? k;

const WEAPONS: Record<string, string> = {
  ak47: "AK-47", m4a1: "M4A4", m4a4: "M4A4", m4a1_silencer: "M4A1-S", awp: "AWP", ssg08: "SSG 08",
  galilar: "Galil AR", famas: "FAMAS", aug: "AUG", sg556: "SG 553", deagle: "Desert Eagle",
  usp_silencer: "USP-S", hkp2000: "P2000", glock: "Glock-18", p250: "P250", tec9: "Tec-9",
  fiveseven: "Five-SeveN", cz75a: "CZ75-Auto", elite: "Dual Berettas", revolver: "R8",
  mac10: "MAC-10", mp9: "MP9", mp7: "MP7", mp5sd: "MP5-SD", ump45: "UMP-45", p90: "P90", bizon: "PP-Bizon",
  nova: "Nova", xm1014: "XM1014", mag7: "MAG-7", sawedoff: "Sawed-Off", negev: "Negev", m249: "M249",
  hegrenade: "HE granata", inferno: "Molotov", molotov: "Molotov", incgrenade: "Incendiary",
  knife: "Pichoq", taser: "Zeus x27", world: "Dunyo", worldspawn: "Dunyo", trigger_hurt: "Dunyo",
  planted_c4: "C4 bomba", c4: "C4 bomba", smokegrenade: "Tutun granata", flashbang: "Flashbang", decoy: "Decoy", g3sg1: "G3SG1", scar20: "SCAR-20",
};
export function weaponLabel(w: string): string {
  const key = w.toLowerCase().replace(/^weapon_/, "");
  if (key.startsWith("knife") || key === "bayonet") return WEAPONS.knife;
  return WEAPONS[key] ?? key;
}

/** Contract doesn't pin the unit; accept both 0..1 fractions and 0..100 percents. */
export function normalizePercents(players: Player[]): Player[] {
  const fraction = (k: "hs_pct" | "kast_pct") =>
    players.length > 0 && players.every((p) => p[k] <= 1) && players.some((p) => p[k] > 0);
  const hs = fraction("hs_pct");
  const kast = fraction("kast_pct");
  if (!hs && !kast) return players;
  return players.map((p) => ({
    ...p,
    hs_pct: hs ? p.hs_pct * 100 : p.hs_pct,
    kast_pct: kast ? p.kast_pct * 100 : p.kast_pct,
  }));
}

/** Which side a team played in a given round, derived from the round's winner info. */
export function teamSideInRound(round: Round, team: TeamKey): Side;
export function teamSideInRound(round: Round, team: TeamKey | null): Side | null;
export function teamSideInRound(round: Round, team: TeamKey | null): Side | null {
  if (!team) return null;
  if (round.winner_team === team) return round.winner;
  return round.winner === "CT" ? "T" : "CT";
}

export function teamName(match: MatchDetail, key: TeamKey): string {
  const t = match.teams.find((x) => x.key === key);
  return t?.name || (key === "team1" ? "1-jamoa" : "2-jamoa");
}

export function ratingClass(r: number): string {
  if (r >= 1.15) return "good";
  if (r < 0.85) return "bad";
  return "";
}
