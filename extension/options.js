const L = globalThis.CsdemoLib;
const $ = (id) => document.getElementById(id);
const status = (t) => ($('status').textContent = t);

chrome.storage.local.get({ server: '', token: '', autoSend: false, cancelDownload: true }).then((s) => {
  $('server').value = s.server;
  $('token').value = s.token;
  $('autoSend').checked = s.autoSend;
  $('cancelDownload').checked = s.cancelDownload;
});

$('save').addEventListener('click', async () => {
  const server = L.normalizeServer($('server').value);
  if (!server) return status("Server manzili noto'g'ri");
  // Ask for access to this one origin only (needed to call the csdemo API).
  const granted = await chrome.permissions.request({ origins: [`${server}/*`] });
  if (!granted) return status('Ruxsat berilmadi');
  await chrome.storage.local.set({
    server,
    token: $('token').value.trim(),
    autoSend: $('autoSend').checked,
    cancelDownload: $('cancelDownload').checked,
  });
  status('Saqlandi');
});

$('test').addEventListener('click', async () => {
  const s = await chrome.storage.local.get({ server: '', token: '' });
  try {
    const r = await fetch(`${s.server}/api/me/token-check`, { headers: { Authorization: `Bearer ${s.token}` } });
    status(r.ok ? 'Ulanish ishlayapti ✔' : `Xato: HTTP ${r.status}`);
  } catch (e) {
    status(`Serverga ulanib bo'lmadi: ${e.message}`);
  }
});
