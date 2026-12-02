import { test } from 'node:test';
import assert from 'node:assert/strict';
import os from 'node:os';
import { GcService, GcError } from '../src/gc.js';
import { createServer } from '../src/server.js';

const quiet = { info() {}, warn() {}, error() {} };

async function withServer(service, opts, fn) {
  const server = createServer(service, opts);
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    await fn(base);
  } finally {
    server.close();
  }
}

const post = (base, path, body, headers = {}) =>
  fetch(base + path, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body) });

test('starts without credentials and reports not_configured', async () => {
  const svc = new GcService({ STATE_DIR: os.tmpdir() }, quiet);
  await withServer(svc, {}, async (base) => {
    const h = await (await fetch(`${base}/health`)).json();
    assert.equal(h.configured, false);
    assert.equal(h.state, 'not_configured');
    const r = await post(base, '/v1/resolve', { share_code: 'CSGO-GADqf-jjyJ8-cSP2r-smZRo-TO2xK' });
    assert.equal(r.status, 503);
    assert.equal((await r.json()).error, 'not_configured');
    const bad = await post(base, '/v1/resolve', { share_code: 'nope' });
    assert.equal(bad.status, 400);
    const guard = await post(base, '/v1/steam-guard', { code: '12345' });
    assert.equal(guard.status, 409);
    assert.equal((await fetch(`${base}/nope`)).status, 404);
  });
});

test('token auth and resolve with a fake GC', async () => {
  const fake = {
    status: () => ({ ok: true, configured: true, state: 'ready', error: null }),
    resolve: async (code) => {
      if (code === 'timeout') throw new GcError('match_not_found', 'no answer', 504);
      return { share_code: code, demo_url: 'http://replay1.valve.net/730/1_2.dem.bz2' };
    },
    submitGuardCode() {},
  };
  await withServer(fake, { token: 's3cret' }, async (base) => {
    assert.equal((await fetch(`${base}/health`)).status, 200); // health needs no token
    assert.equal((await post(base, '/v1/resolve', { share_code: 'x' })).status, 401);
    const auth = { Authorization: 'Bearer s3cret' };
    const ok = await post(base, '/v1/resolve', { share_code: 'CSGO-abc' }, auth);
    assert.equal(ok.status, 200);
    assert.equal((await ok.json()).demo_url, 'http://replay1.valve.net/730/1_2.dem.bz2');
    const to = await post(base, '/v1/resolve', { share_code: 'timeout' }, auth);
    assert.equal(to.status, 504);
    assert.equal((await to.json()).error, 'match_not_found');
  });
});

test('configured service paces and serializes requests', async () => {
  const svc = new GcService({ STEAM_BOT_USERNAME: 'bot', STEAM_BOT_PASSWORD: 'pw', GC_MIN_INTERVAL_MS: '50', STATE_DIR: os.tmpdir() }, quiet);
  assert.equal(svc.status().configured, true);
  assert.equal(svc.status().bot, 'b***t');
  await assert.rejects(svc.resolve('bad'), (e) => e.code === 'invalid_share_code');
  svc.close();
});
