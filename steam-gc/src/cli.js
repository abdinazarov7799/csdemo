// Helper for the owner, run inside the container:
//   docker compose exec steam-gc node src/cli.js status
//   docker compose exec steam-gc node src/cli.js guard ABCDE
//   docker compose exec steam-gc node src/cli.js resolve CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx
const base = `http://127.0.0.1:${process.env.PORT || 8090}`;
const headers = { 'Content-Type': 'application/json' };
if (process.env.STEAM_GC_TOKEN) headers.Authorization = `Bearer ${process.env.STEAM_GC_TOKEN}`;

const [cmd, arg] = process.argv.slice(2);
let res;
if (cmd === 'status') res = await fetch(`${base}/health`);
else if (cmd === 'guard' && arg) res = await fetch(`${base}/v1/steam-guard`, { method: 'POST', headers, body: JSON.stringify({ code: arg }) });
else if (cmd === 'resolve' && arg) res = await fetch(`${base}/v1/resolve`, { method: 'POST', headers, body: JSON.stringify({ share_code: arg }) });
else {
  console.log('usage: node src/cli.js status | guard <CODE> | resolve <SHARE_CODE>');
  process.exit(2);
}
console.log(res.status, JSON.stringify(await res.json(), null, 2));
process.exit(res.ok ? 0 : 1);
