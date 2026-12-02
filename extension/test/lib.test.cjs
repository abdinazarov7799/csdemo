const { test } = require('node:test');
const assert = require('node:assert/strict');
const L = require('../lib.js');

const ROOM = '1-0123abcd-0123-4567-89ab-0123456789ab';

test('parseRoomId', () => {
  assert.equal(L.parseRoomId(`https://www.faceit.com/en/cs2/room/${ROOM}`), ROOM);
  assert.equal(L.parseRoomId(`https://www.faceit.com/ru/cs2/room/${ROOM}/scoreboard`), ROOM);
  assert.equal(L.parseRoomId('https://www.faceit.com/en/players/someone'), null);
});

test('isFaceitDemoUrl', () => {
  assert.ok(L.isFaceitDemoUrl('https://demos-us-east.backblaze.faceit-cdn.net/cs2/1-abc-1-1.dem.zst'));
  assert.ok(L.isFaceitDemoUrl('https://s3.us-east-005.backblazeb2.com/faceit/cs2/1-abc-1-1.dem.zst?X-Amz-Signature=x'));
  assert.ok(!L.isFaceitDemoUrl('http://demos-us-east.backblaze.faceit-cdn.net/cs2/1.dem.zst'));
  assert.ok(!L.isFaceitDemoUrl('https://evil.com/cs2/1.dem.zst'));
  assert.ok(!L.isFaceitDemoUrl('https://faceit-cdn.net.evil.com/cs2/1.dem.zst'));
  assert.ok(!L.isFaceitDemoUrl('https://demos.faceit-cdn.net/other/file.zip'));
  assert.ok(!L.isFaceitDemoUrl('not a url'));
});

test('shouldSend respects arming and auto mode', () => {
  const url = 'https://demos-eu.backblaze.faceit-cdn.net/cs2/x.dem.zst';
  assert.equal(L.shouldSend(url, null, false, 1000), false);
  assert.equal(L.shouldSend(url, { until: 2000 }, false, 1000), true);
  assert.equal(L.shouldSend(url, { until: 500 }, false, 1000), false);
  assert.equal(L.shouldSend(url, null, true, 1000), true);
  assert.equal(L.shouldSend('https://example.com/a.pdf', null, true, 1000), false);
});

test('importRequest and normalizeServer', () => {
  assert.equal(L.normalizeServer(' https://csdemo.example.uz/import '), 'https://csdemo.example.uz');
  assert.equal(L.normalizeServer('javascript:alert(1)'), null);
  const r = L.importRequest('https://h', 'csd_t', 'https://demos.faceit-cdn.net/cs2/x.dem.zst', ROOM);
  assert.equal(r.url, 'https://h/api/imports/url');
  assert.equal(r.init.headers.Authorization, 'Bearer csd_t');
  assert.deepEqual(JSON.parse(r.init.body), { url: 'https://demos.faceit-cdn.net/cs2/x.dem.zst', source: 'faceit', faceit_match_id: ROOM });
});
