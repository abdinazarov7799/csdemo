import { test } from 'node:test';
import assert from 'node:assert/strict';
import { decodeShareCode, summarizeMatch } from '../src/match.js';

test('decodes known share code vectors', () => {
  assert.deepEqual(decodeShareCode('CSGO-GADqf-jjyJ8-cSP2r-smZRo-TO2xK'), {
    matchId: '3230642215713767580',
    outcomeId: '3230647599455273103',
    token: 55788,
  });
  assert.deepEqual(decodeShareCode('CSGO-vGqmL-vb2x2-nTQtU-e9dco-qWHzN'), {
    matchId: '3354591898827227340',
    outcomeId: '3354598500191961136',
    token: 7780,
  });
  assert.throws(() => decodeShareCode('CSGO-xxx'));
  assert.throws(() => decodeShareCode(undefined));
});

const url = 'http://replay129.valve.net/730/003638895521671676017_1102521424.dem.bz2';
const round = (extra) => ({
  reservationid: '1102521424',
  reservation: { account_ids: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] },
  team_scores: [13, 9],
  match_duration: 2400,
  ...extra,
});

test('summarizes a premier match', () => {
  const m = {
    matchid: '3638895521671676017',
    matchtime: 1764600000,
    roundstatsall: [round({ b_switched_teams: true }), round({ map: url, b_switched_teams: true })],
  };
  const s = summarizeMatch(m, 'CSGO-x');
  assert.equal(s.demo_url, url);
  assert.equal(s.game_type, 'premier');
  assert.equal(s.match_id, '3638895521671676017');
  assert.equal(s.match_time, 1764600000);
  assert.deepEqual(s.team_scores, [13, 9]);
  assert.equal(s.player_count, 10);
});

test('competitive, wingman and missing url', () => {
  assert.equal(summarizeMatch({ roundstatsall: [round({ map: url })] }).game_type, 'competitive');
  const wing = round({ reservation: { account_ids: [1, 2, 3, 4, 0, 0] } });
  assert.equal(summarizeMatch({ roundstatsall: [wing] }).game_type, 'wingman');
  const bad = summarizeMatch({ roundstatsall: [round({ map: 'http://evil.example/x.dem.bz2' })] });
  assert.equal(bad.demo_url, null);
  assert.equal(summarizeMatch({}).demo_url, null);
});
