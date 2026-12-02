// Generates deterministic, contract-shaped mock fixtures for VITE_USE_MOCKS=1.
// Usage: node scripts/gen-mocks.mjs   (writes src/mocks/fixtures/*.json)
import { writeFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "src", "mocks", "fixtures");
const TICKRATE = 64;
const FREEZE_S = 20;
const POST_S = 7;

function mulberry32(a) {
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function genMatch(cfg) {
  const R = mulberry32(cfg.seed);
  const pick = (arr) => arr[Math.floor(R() * arr.length)];
  const weighted = (items, w) => {
    const total = items.reduce((s, it) => s + w(it), 0);
    let x = R() * total;
    for (const it of items) { x -= w(it); if (x <= 0) return it; }
    return items[items.length - 1];
  };
  const r1 = (x) => Math.round(x * 10) / 10;
  const r2 = (x) => Math.round(x * 100) / 100;

  const players = [];
  cfg.rosters.forEach((roster, ti) => {
    roster.forEach((p) => players.push({ ...p, team: ti === 0 ? "team1" : "team2" }));
  });
  const byName = Object.fromEntries(players.map((p) => [p.name, p]));
  const other = (t) => (t === "team1" ? "team2" : "team1");
  const swap = (s) => (s === "CT" ? "T" : "CT");

  const sideOf = (team, n) => {
    const start = team === "team1" ? cfg.start1 : swap(cfg.start1);
    if (n <= 12) return start;
    if (n <= 24) return swap(start);
    const otHalf = Math.floor((n - 25) / 3); // OT: stay on 2nd-half side, then swap every 3
    return otHalf % 2 === 0 ? swap(start) : start;
  };

  const st = Object.fromEntries(players.map((p) => [p.steamid, {
    kills: 0, deaths: 0, assists: 0, hs: 0, kastRounds: 0, dmg: 0, fk: 0, fd: 0,
    mk: [0, 0, 0, 0, 0, 0], cw: 0, ca: 0, mvps: 0,
  }]));

  const rounds = [];
  const kills = [];
  const highlights = [];
  let tick = 320 + Math.floor(R() * 200);
  let s1 = 0, s2 = 0;

  cfg.winners.forEach((w, idx) => {
    const n = idx + 1;
    const winnerTeam = w === 1 ? "team1" : "team2";
    const loserTeam = other(winnerTeam);
    const winnerSide = sideOf(winnerTeam, n);
    const special = cfg.specials[n] || {};
    let reason = special.reason;
    if (!reason) {
      const x = R();
      reason = winnerSide === "T" ? (x < 0.66 ? "ct_killed" : "bomb_exploded")
        : x < 0.6 ? "t_killed" : x < 0.85 ? "bomb_defused" : "time_ran_out";
    }
    const loserTarget = special.loserLeft ?? (["bomb_exploded", "time_ran_out"].includes(reason)
      ? 1 + Math.floor(R() * 3) : 0);

    const alive = {
      team1: players.filter((p) => p.team === "team1"),
      team2: players.filter((p) => p.team === "team2"),
    };
    const startTick = tick;
    const liveTick = startTick + FREEZE_S * TICKRATE;
    let t = 6 + R() * 26;
    const rk = [];
    const roundKillsBy = {};
    const diedAt = {};
    const clutch = {};
    const script = special.script ? [...special.script] : null;

    const pistol = n === 1 || n === 13;
    const weaponFor = (p, side) => {
      if (pistol) return side === "T" ? pick(["glock", "glock", "glock", "deagle", "p250", "tec9"])
        : pick(["usp_silencer", "usp_silencer", "hkp2000", "deagle", "p250", "fiveseven"]);
      const x = R();
      if (x < 0.04) return pick(["hegrenade", "inferno", "molotov"]);
      if (x < 0.06) return "knife";
      if (p.awper && R() < 0.7) return "awp";
      if (n === 2 || n === 14) return side === "T" ? pick(["mac10", "galilar", "ak47", "tec9"]) : pick(["mp9", "famas", "m4a1_silencer", "ump45"]);
      return side === "T" ? pick(["ak47", "ak47", "ak47", "ak47", "galilar", "deagle", "ssg08"])
        : pick(["m4a1_silencer", "m4a1_silencer", "m4a1", "famas", "deagle", "aug"]);
    };

    // Pre-decide how many winners die, then randomly interleave kill order.
    const x = R();
    const winnerDeaths = x < 0.08 ? 0 : x < 0.3 ? 1 : x < 0.58 ? 2 : x < 0.86 ? 3 : 4;
    const order = [];
    for (let i = 0; i < 5 - loserTarget; i++) order.push(winnerTeam);
    for (let i = 0; i < winnerDeaths; i++) order.splice(Math.floor(R() * (order.length - 1)), 0, loserTeam);

    while (alive[loserTeam].length > loserTarget && alive[winnerTeam].length > 0) {
      let killerTeam, killer, victim;
      const step = script ? script.shift() : null;
      if (step) {
        killer = byName[step.k];
        killerTeam = killer.team;
        victim = step.v ? byName[step.v] : weighted(alive[other(killerTeam)], (p) => 1.6 - p.skill);
      } else {
        killerTeam = order.shift() ?? winnerTeam;
        if (alive[winnerTeam].length === 1) killerTeam = winnerTeam;
        killer = weighted(alive[killerTeam], (p) => p.skill * p.skill);
        victim = weighted(alive[other(killerTeam)], (p) => 1.6 - p.skill);
      }
      const victimTeam = other(killerTeam);
      const side = sideOf(killerTeam, n);
      const weapon = weaponFor(killer, side);
      const isNade = ["hegrenade", "inferno", "molotov"].includes(weapon);
      const scoped = weapon === "awp" || weapon === "ssg08";
      const hs = !isNade && weapon !== "knife" && R() < (scoped ? 0.12 : 0.36 + killer.skill * 0.12);
      const assistCands = alive[killerTeam].filter((p) => p !== killer);
      const assister = assistCands.length && R() < 0.23 ? pick(assistCands) : null;
      const dist = weapon === "knife" ? 1 + R() : isNade ? 3 + R() * 10 : scoped ? 12 + R() * 38 : 3 + R() * 28;
      const kTick = liveTick + Math.round(t * TICKRATE);
      const kill = {
        round: n, tick: kTick, time_in_round_s: r1(t),
        attacker_steamid: killer.steamid, attacker_name: killer.name, attacker_team: killerTeam,
        victim_steamid: victim.steamid, victim_name: victim.name, victim_team: victimTeam,
        assister_name: assister ? assister.name : null,
        weapon, headshot: hs,
        wallbang: !isNade && weapon !== "knife" && R() < 0.04,
        through_smoke: !isNade && weapon !== "knife" && R() < 0.06,
        noscope: scoped && R() < 0.12,
        attacker_blind: !isNade && R() < 0.04,
        distance_m: isNade ? null : r1(dist),
      };
      kills.push(kill); rk.push(kill);
      if (rk.length === 1) { st[killer.steamid].fk++; st[victim.steamid].fd++; }
      st[killer.steamid].kills++; if (hs) st[killer.steamid].hs++;
      st[victim.steamid].deaths++;
      if (assister) st[assister.steamid].assists++;
      roundKillsBy[killer.steamid] = (roundKillsBy[killer.steamid] || []).concat(kill);
      diedAt[victim.steamid] = { t, by: killer.steamid };
      alive[victimTeam] = alive[victimTeam].filter((p) => p !== victim);
      // clutch detection: first time a team is down to one player
      for (const tm of ["team1", "team2"]) {
        if (!clutch[tm] && alive[tm].length === 1 && alive[other(tm)].length > 0) {
          clutch[tm] = { player: alive[tm][0], vs: alive[other(tm)].length, tick: kTick };
        }
      }
      t += R() < 0.3 ? 0.4 + R() * 2.5 : 2 + R() * 13;
      if (t > 112) t = 112 - R() * 3;
    }

    let endT = t;
    if (reason === "bomb_exploded") endT = Math.max(t + 8, 75 + R() * 30);
    if (reason === "bomb_defused") endT = Math.max(t + 6, 70 + R() * 35);
    if (reason === "time_ran_out") endT = 115;
    const endTick = liveTick + Math.round(endT * TICKRATE);

    // CTs still alive (out of range) when the bomb explodes can die to it: a "world" death.
    if (reason === "bomb_exploded" && alive[loserTeam].length && R() < 0.6) {
      const victim = alive[loserTeam][0];
      const k = {
        round: n, tick: endTick, time_in_round_s: r1(endT),
        attacker_steamid: null, attacker_name: "world", attacker_team: null,
        victim_steamid: victim.steamid, victim_name: victim.name, victim_team: loserTeam,
        assister_name: null, weapon: "planted_c4", headshot: false, wallbang: false, through_smoke: false,
        noscope: false, attacker_blind: false, distance_m: null,
      };
      kills.push(k); rk.push(k);
      st[victim.steamid].deaths++;
      diedAt[victim.steamid] = { t: endT, by: null };
      alive[loserTeam] = alive[loserTeam].filter((p) => p !== victim);
    }

    if (winnerTeam === "team1") s1++; else s2++;
    rounds.push({
      number: n, winner: winnerSide, winner_team: winnerTeam, reason,
      start_tick: startTick, end_tick: endTick, score_team1: s1, score_team2: s2,
    });

    // per-round stats: KAST, damage, multikills, mvp
    const traded = (sid) => {
      const d = diedAt[sid]; if (!d) return false;
      return rk.some((k) => k.victim_steamid === d.by && k.time_in_round_s > d.t && k.time_in_round_s - d.t <= 5);
    };
    for (const p of players) {
      const s = st[p.steamid];
      const pk = (roundKillsBy[p.steamid] || []).length;
      const assisted = rk.some((k) => k.assister_name === p.name);
      if (pk > 0 || assisted || !diedAt[p.steamid] || traded(p.steamid)) s.kastRounds++;
      s.dmg += pk * (78 + R() * 22) + R() * 38 + (assisted ? 30 : 0);
      if (pk >= 1) s.mk[Math.min(pk, 5)]++;
      if (pk >= 3) {
        const ks = roundKillsBy[p.steamid];
        highlights.push({
          round: n, steamid: p.steamid, player_name: p.name,
          kind: pk === 5 ? "ace" : pk === 4 ? "4k" : "3k",
          detail: pk === 5 ? "ace" : `${pk}k`,
          start_tick: ks[0].tick - 3 * TICKRATE, end_tick: ks[ks.length - 1].tick + 2 * TICKRATE, kills: pk,
        });
      }
    }
    for (const tm of ["team1", "team2"]) {
      const c = clutch[tm]; if (!c) continue;
      st[c.player.steamid].ca++;
      if (tm === winnerTeam) {
        st[c.player.steamid].cw++;
        const ks = (roundKillsBy[c.player.steamid] || []).filter((k) => k.tick >= c.tick);
        highlights.push({
          round: n, steamid: c.player.steamid, player_name: c.player.name, kind: "clutch",
          detail: `1v${c.vs}`, start_tick: c.tick - 2 * TICKRATE,
          end_tick: (ks.length ? ks[ks.length - 1].tick : c.tick) + 3 * TICKRATE, kills: ks.length,
        });
      }
    }
    if (special.ninja) {
      const p = byName[special.ninja];
      highlights.push({
        round: n, steamid: p.steamid, player_name: p.name, kind: "ninja_defuse",
        detail: `${alive[loserTeam].length} T alive`, start_tick: endTick - 8 * TICKRATE, end_tick: endTick + TICKRATE,
        kills: (roundKillsBy[p.steamid] || []).length,
      });
    }
    const winners = alive[winnerTeam].length ? players.filter((p) => p.team === winnerTeam) : [];
    if (winners.length) {
      const mvp = special.ninja ? byName[special.ninja]
        : winners.reduce((a, b) => ((roundKillsBy[b.steamid] || []).length > (roundKillsBy[a.steamid] || []).length ? b : a));
      st[mvp.steamid].mvps++;
    }
    tick = endTick + POST_S * TICKRATE;
  });

  const N = rounds.length;
  const outPlayers = players.map((p) => {
    const s = st[p.steamid];
    const kpr = s.kills / N, dpr = s.deaths / N, apr = s.assists / N;
    const kast = (s.kastRounds / N) * 100;
    const adr = s.dmg / N;
    const impact = 2.13 * kpr + 0.42 * apr - 0.41;
    const rating = 0.0073 * kast + 0.3591 * kpr - 0.5329 * dpr + 0.2372 * impact + 0.0032 * adr + 0.1587;
    return {
      steamid: p.steamid, name: p.name, team: p.team,
      kills: s.kills, deaths: s.deaths, assists: s.assists,
      kd: r2(s.deaths ? s.kills / s.deaths : s.kills),
      adr: r1(adr), hs_pct: r1(s.kills ? (s.hs / s.kills) * 100 : 0), kast_pct: r1(kast),
      rating: r2(rating), first_kills: s.fk, first_deaths: s.fd,
      mk_2k: s.mk[2], mk_3k: s.mk[3], mk_4k: s.mk[4], mk_5k: s.mk[5],
      clutches_won: s.cw, clutches_attempted: s.ca,
      utility_damage: Math.round(40 + R() * 260 * p.skill), flash_assists: Math.floor(R() * 6), mvps: s.mvps,
    };
  });

  highlights.sort((a, b) => a.round - b.round || a.start_tick - b.start_tick);
  highlights.forEach((h, i) => { h.id = cfg.id * 1000 + i + 1; });
  const orderedHl = highlights.map(({ id, ...rest }) => ({ id, ...rest }));

  const detail = {
    id: cfg.id, map: cfg.map, status: "parsed", error: null, tickrate: TICKRATE, rounds_total: N,
    teams: [
      { key: "team1", name: cfg.teamNames[0], score: s1, start_side: cfg.start1 },
      { key: "team2", name: cfg.teamNames[1], score: s2, start_side: swap(cfg.start1) },
    ],
    players: outPlayers, rounds, highlights: orderedHl,
  };
  const lastTick = rounds[N - 1].end_tick;
  const summary = {
    id: cfg.id, map: cfg.map, played_at: cfg.playedAt, uploaded_at: cfg.uploadedAt,
    // final score of the team that finished on each side
    score_t: sideOf("team1", N) === "T" ? s1 : s2,
    score_ct: sideOf("team1", N) === "CT" ? s1 : s2,
    team1_name: cfg.teamNames[0], team2_name: cfg.teamNames[1], team1_score: s1, team2_score: s2,
    rounds: N, status: "parsed", duration_s: Math.round(lastTick / TICKRATE),
  };
  return { detail, summary, kills };
}

const sid = (n) => `765611980${String(41230000 + n * 7919).padStart(8, "0")}`;
const rosterA = [
  { name: "Jasur", skill: 1.0 }, { name: "bek_awp", skill: 0.95, awper: true }, { name: "Timur", skill: 0.85 },
  { name: "nodir.exe", skill: 0.8 }, { name: "Sardor", skill: 0.7 },
].map((p, i) => ({ ...p, steamid: sid(i + 1) }));
const rosterB = [
  { name: "kxnzx", skill: 0.95 }, { name: "Shoxa", skill: 0.85, awper: true }, { name: "Dilik", skill: 0.8 },
  { name: "Aziz7", skill: 0.8 }, { name: "R0ma", skill: 0.78 },
].map((p, i) => ({ ...p, steamid: sid(i + 11) }));
const rosterC = [
  { name: "zver", skill: 0.9 }, { name: "Muxa", skill: 0.85 }, { name: "elbek", skill: 0.8, awper: true },
  { name: "Doniyor", skill: 0.75 }, { name: "frosty", skill: 0.7 },
].map((p, i) => ({ ...p, steamid: sid(i + 21) }));

// Match 3: Mirage, 13-9, regulation only (22 rounds), with an ace, a 1v3 clutch and a ninja defuse.
const m3 = genMatch({
  id: 3, seed: 20261130, map: "de_mirage", start1: "CT",
  teamNames: ["Team Jasur", "Team kxnzx"], rosters: [rosterA, rosterB],
  playedAt: null, uploadedAt: "2026-11-30T21:05:13Z",
  winners: [1, 1, 2, 1, 2, 1, 1, 2, 2, 1, 1, 2, /* half */ 2, 1, 1, 2, 1, 2, 1, 1, 2, 1],
  specials: {
    7: { reason: "t_killed", script: ["kxnzx", "Shoxa", "Dilik", "Aziz7", "R0ma"].map((v) => ({ k: "Jasur", v })) },
    11: { reason: "bomb_defused", loserLeft: 2, ninja: "nodir.exe",
      script: [{ k: "Shoxa", v: "Jasur" }, { k: "nodir.exe", v: "R0ma" }, { k: "kxnzx", v: "Timur" },
        { k: "Dilik", v: "Sardor" }, { k: "bek_awp", v: "Aziz7" }, { k: "Shoxa", v: "bek_awp" }, { k: "nodir.exe", v: "Dilik" }] },
    17: { reason: "ct_killed",
      script: [{ k: "kxnzx", v: "Sardor" }, { k: "Timur", v: "R0ma" }, { k: "Aziz7", v: "bek_awp" },
        { k: "Shoxa", v: "Jasur" }, { k: "Dilik", v: "nodir.exe" },
        { k: "Timur", v: "Aziz7" }, { k: "Timur", v: "kxnzx" }, { k: "Timur", v: "Dilik" }, { k: "Timur", v: "Shoxa" }] },
  },
});

// Match 2: Ancient, 12-12 then OT 4-1 -> 16-13 (29 rounds).
const m2 = genMatch({
  id: 2, seed: 777, map: "de_ancient", start1: "T",
  teamNames: ["Team Jasur", "Team zver"], rosters: [rosterA, rosterC],
  playedAt: null, uploadedAt: "2026-11-28T20:31:40Z",
  winners: [2, 2, 1, 1, 2, 1, 2, 2, 1, 1, 2, 1, /* half */ 1, 2, 1, 2, 2, 1, 2, 1, 2, 1, 2, 1, /* OT */ 1, 2, 1, 1, 1],
  specials: {},
});

const failed = {
  id: 1, map: "de_inferno", played_at: null, uploaded_at: "2026-11-27T22:14:02Z",
  score_t: 0, score_ct: 0, team1_name: "", team2_name: "", team1_score: 0, team2_score: 0,
  rounds: 0, status: "failed", duration_s: 0,
};
const failedDetail = {
  id: 1, map: "de_inferno", status: "failed", error: "demo parse error: unexpected end of file (truncated demo?)",
  tickrate: 64, rounds_total: 0, teams: [], players: [], rounds: [], highlights: [],
};

mkdirSync(OUT, { recursive: true });
const w = (f, d) => writeFileSync(join(OUT, f), JSON.stringify(d, null, 1) + "\n");
w("matches.json", [m3.summary, m2.summary, failed]);
w("match-3.json", m3.detail);
w("match-3-kills.json", m3.kills);
w("match-2.json", m2.detail);
w("match-2-kills.json", m2.kills);
w("match-1.json", failedDetail);
for (const m of [m3, m2]) {
  console.log(m.detail.map, m.summary.team1_score, m.summary.team2_score, "kills", m.kills.length,
    "hl", m.detail.highlights.map((h) => `${h.round}:${h.kind}:${h.player_name}:${h.detail}`).join(" "));
  console.log(m.detail.players.map((p) => `${p.name} ${p.kills}-${p.deaths}-${p.assists} adr${p.adr} kast${p.kast_pct} r${p.rating}`).join("\n"));
}
