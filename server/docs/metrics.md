# Deep metrics (phase 4)

Computed once per match from full-rate (64 Hz) tick data while the demo still
exists (`csdemo/analytics/metrics.py`), stored per player per match in
`player_match_metrics.data` (with raw counters `_counts` and samples `_samples`
so profile pages aggregate exactly across matches: counters are summed, medians
are taken over the pooled samples). Recompute after a definition change with
`python -m csdemo.analytics recompute` (uses the stored tick files, no demo
needed).

Labels: **[Leetify]** = follows Leetify's published definition; **[own]** = our
own definition because none is public (or Leetify's needs data we don't have);
**[std]** = common community definition.

Sources (checked 2026-12-02):

* Leetify stats glossary — <https://leetify.com/blog/leetify-stats-glossary>
* Leetify "Enemy actually spotted" (how they detect first sight) — <https://leetify.com/blog/enemy-actually-spotted/>
* Leetify CS2 benchmarks post — <https://leetify.com/blog/cs2-benchmarks/>
* CS2 weapon max speeds and grenade prices: `scripts/weapons.vdata` from the CS2 depot
  (mirrored by SteamDatabase/GameTracking-CS2): AK-47 215, M4A4 225, M4A1-S 225,
  Galil AR 215, FAMAS 220, AUG 220, SG 553 210 u/s; flash $200, smoke $300,
  HE $300, molotov $400, incendiary $500, decoy $50.

## How "first sight" is determined (important limitation)

Leetify traces visibility against map geometry. We have no map geometry, so we
use the game's own spotted state (`m_bSpottedByMask`, demoparser2 prop
`approximate_spotted_by`). In all test demos the game refreshes that mask only
every **33 ticks (~0.5 s)** (`spotted_interval_ticks` in the metrics result,
detected per demo as the most common gap between mask changes). Therefore:

* the *onset* of a sighting is the first tick where attacker A's bit is set in
  victim V's mask (gaps < 8 ticks are bridged);
* the *estimated first sight* is `onset − interval/2` (middle of the refresh gap
  in which V really became visible); if the flag only turned on after A already
  damaged V (within one refresh), first sight = halfway between the previous
  refresh and the damage;
* never earlier than the round's freeze end.

All aim timings and angles below are relative to this estimate, so they carry an
error of roughly ±0.25 s. They are **not comparable to Leetify's numbers**; use
them to compare players/matches within csdemo. The UI labels them "taxminiy".
Bots (steamid 0) are not part of the spotted mask, so aim metrics vs bots are missing.

An **engagement** = the first bullet damage (gun, not grenade/knife/world) A
deals to enemy V that can be tied to a sighting (one engagement per sighting).

## Aim

| key | definition | label |
|---|---|---|
| `ttd_ms` | Time to damage: first damage tick − estimated first sight, per engagement; engagements ≥ 1 s are dropped; **median**. | [Leetify] (sight detection: own) |
| `crosshair_placement_deg` | Angle between A's view vector (yaw/pitch at estimated first sight) and the vector from A's eye to V's head (eye height 64 u, −18 u × duck amount, same for the target); **median**. Leetify measures how far the crosshair had to move; we measure the angular error at first sight, which is the same quantity when the player flicks straight to the target. | [Leetify]-like / [own] |
| `preaim_pct` | Share of engagements whose crosshair placement error ≤ 5°. | [own] |
| `reaction_ms` | From estimated first sight until the crosshair moved ≥ 2° towards V (error decreased by 2° vs first sight) or A fired, whichever first; median. | [own] |
| `counter_strafe_pct` | Rifle shots (AK, M4A4, M4A1-S, Galil, FAMAS, AUG, SG 553) fired while an enemy is spotted, not crouched (duck < 0.5), not airborne: good if horizontal speed < 34 % of the weapon's max speed. good / all. | [Leetify] |
| `first_shot_acc_pct` | Shots fired ≥ 0.4 s after the shooter's previous shot, with an enemy spotted, shotguns excluded: hit / shots. | [own] |
| `spray_acc_pct` | Rifles, enemy spotted, runs of ≥ 3 consecutive shots (≤ 10 ticks apart); shots 2..n of a run: hit / shots. | [Leetify] (which shots count: own) |
| `accuracy_spotted_pct` | Gun shots fired while ≥ 1 alive enemy has the shooter's bit in its spotted mask: hit / shots. | [Leetify] |
| `accuracy_pct` | All gun shots: hit / shots. | [std] |
| `head_acc_pct` | Hits on enemies in the head hitgroup / all hits on enemies, AWP excluded. | [Leetify] |

A shot *hits* when a `player_hurt` on an enemy by the shooter (gun weapon)
happens 0–2 ticks after it; each shot counts once (shotgun pellets → one hit).

## Utility

| key | definition | label |
|---|---|---|
| `flashes_thrown`, `he_thrown`, `molotovs_thrown`, `smokes_thrown`, `decoys_thrown` | Detonations by thrower (molotov = molotov + incendiary). | [std] |
| `enemies_flashed`, `enemies_flashed_per_flash` | Enemies blinded > 1.1 s by the flash / flashes thrown. | [Leetify] |
| `teammates_flashed_per_flash` | Teammates (incl. self) blinded > 1.1 s / flashes thrown. | [Leetify] |
| `avg_blind_time_s` | Per flash, the longest enemy blind; averaged over flashes that blinded ≥ 1 enemy. | [Leetify] |
| `enemy_blind_time_s` | Sum of enemy blind durations (> 1.1 s). | [std] |
| `flash_kills`, `flash_kills_per_flash` | Enemies (blinded > 1.1 s) killed by anyone while still blind from your flash. | [Leetify] |
| `he_damage`, `he_damage_per_he`, `he_team_damage` | HE health damage to enemies (capped at remaining HP) / HEs thrown; team damage separately. | [Leetify] |
| `molotov_damage`, `molotov_damage_per_molotov` | Same for molotov/incendiary fire. | [std] |
| `ct_smokes_stopped_push_pct` | CT-side smokes where a living T was within 800 u (2D) of the smoke centre at any time while the smoke existed. | [Leetify] |
| `unused_util_on_death` | Average $ value of grenades in the inventory at death (prices above). | [Leetify] |
| `utility_thrown_per_round` | All grenades thrown / rounds played. | [std] |

## Trades and duels

| key | definition | label |
|---|---|---|
| `trade_kill_opps` | A teammate T is killed by enemy K while you are alive within 1500 u of T. | [own] (Leetify's opportunity rules are not public) |
| `trade_kill_attempts_pct` | …and you damaged K within 5 s. | [own] |
| `trade_kill_pct`, `trade_kills` | …and you killed K within 5 s (5 s = existing `TRADE_WINDOW_S`). | [std] window, [own] opportunity |
| `traded_death_opps`, `traded_death_pct` | You die with ≥ 1 teammate alive within 1500 u; traded if a teammate kills your killer within 5 s. | [own] |
| `opening_attempts`, `opening_win_pct` (+ `_t`, `_ct`) | First enemy kill of the round: attacker wins, victim loses. | [std] |
| `entry_attempts`, `entry_success_pct` | Opening duels on the T side. | [own] |
| `opening_kill_round_win_pct` | Rounds won after you got the opening kill. | [std] |
| `avg_kill_distance_m`, `wallbang_kills`, `smoke_kills`, `blind_kills`, `noscope_kills` | From kill events. | [std] |
| `damage_taken_per_round`, `time_alive_per_round_s` | Enemy damage received; freeze end → death (or round end). | [std] |

## Economy

Team average `current_equip_value` of the round's participants **5 s after
freeze end**. Buy type [own thresholds]: `pistol` (round 1 and first round after
halftime), `eco` < $1500, `force` $1500–3499, `full` ≥ $3500. Per player:
`avg_equip_value`, `rounds_<type>`, `win_pct_<type>`. Per round per team the
types are stored in `match_analytics.economy` and shown in the replay/metrics tab.

## Benchmarks per skill level

Not shown. Leetify's CS2 benchmark post (2024-03-27) only describes the method
(percentile colour bands per rank: bottom 10 % / 10–30 / 30–70 / 70–90 / top
10 %) and publishes the per-rank values as images on their site, not as data;
no other public source with per-Premier-band / per-FACEIT-level values for
these metrics was found. Because our first-sight detection also differs from
Leetify's, their numbers would not be comparable anyway.

## csdemo.uz's 37 metrics

csdemo.uz's metric list could not be retrieved (site not reachable from the
build sandbox; its public page lists only feature categories). Implemented:
the ~55 values above plus the phase 1 scoreboard stats (K/D/A, ADR, HS %, KAST,
rating, first kills/deaths, multi-kills, clutches, utility damage, flash
assists, MVPs). Not implemented: Leetify Rating / Aim / Utility / Positioning
ratings (formulas not public), true visibility-based metrics (need map
geometry), "shots while moving" for pistols/SMGs, positioning / map control.
