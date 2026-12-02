// Small internal HTTP API (not exposed outside the compose network).
//   GET  /health            -> { ok, configured, state, error }
//   POST /v1/resolve        { share_code } -> match summary (see match.js)
//   POST /v1/steam-guard    { code } -> submit a Steam Guard code when state == steam_guard_required
// Optional auth: Authorization: Bearer $STEAM_GC_TOKEN
import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { GcError, GcService } from './gc.js';

function send(res, status, body) {
  const data = JSON.stringify(body);
  res.writeHead(status, { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data) });
  res.end(data);
}

async function readJson(req, limit = 16 * 1024) {
  let size = 0;
  const chunks = [];
  for await (const c of req) {
    size += c.length;
    if (size > limit) throw new GcError('too_large', 'request body too large', 413);
    chunks.push(c);
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString() || '{}');
  } catch {
    throw new GcError('bad_json', 'invalid JSON', 400);
  }
}

export function createServer(service, { token = '' } = {}) {
  return http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://x');
      if (req.method === 'GET' && url.pathname === '/health') return send(res, 200, service.status());
      if (token && req.headers.authorization !== `Bearer ${token}`) {
        return send(res, 401, { error: 'unauthorized', message: 'bad or missing token' });
      }
      if (req.method === 'POST' && url.pathname === '/v1/resolve') {
        const body = await readJson(req);
        const result = await service.resolve(String(body.share_code ?? ''));
        return send(res, 200, result);
      }
      if (req.method === 'POST' && url.pathname === '/v1/steam-guard') {
        const body = await readJson(req);
        service.submitGuardCode(String(body.code ?? ''));
        return send(res, 202, { ok: true });
      }
      return send(res, 404, { error: 'not_found', message: 'unknown endpoint' });
    } catch (err) {
      if (err instanceof GcError) return send(res, err.status, { error: err.code, message: err.message });
      console.error(err);
      return send(res, 500, { error: 'internal', message: String(err?.message ?? err) });
    }
  });
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.PORT || 8090);
  // With bot credentials the service can act as that Steam account: never run it
  // without the shared token (the api sends it as CSDEMO_STEAM_GC_TOKEN).
  if (process.env.STEAM_BOT_USERNAME && !process.env.STEAM_GC_TOKEN) {
    console.error('steam-gc: STEAM_BOT_USERNAME is set but STEAM_GC_TOKEN is empty - refusing to start. '
      + 'Set STEAM_GC_TOKEN in .env (e.g. openssl rand -hex 32).');
    process.exit(78);
  }
  const service = new GcService(process.env);
  const server = createServer(service, { token: process.env.STEAM_GC_TOKEN || '' });
  server.listen(port, process.env.HOST || '0.0.0.0', () => {
    const s = service.status();
    console.log(`steam-gc listening on :${port} (configured=${s.configured}, state=${s.state})`);
    if (!s.configured) console.log('steam-gc: not configured - set STEAM_BOT_USERNAME / STEAM_BOT_PASSWORD');
  });
  const stop = () => {
    service.close();
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 3000).unref();
  };
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
}
