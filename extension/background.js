// Service worker: when a FACEIT demo download starts (after the user, or our button,
// pressed "Watch demo"), send its short-lived signed URL to the csdemo server, which
// downloads it immediately. Only FACEIT demo URLs are ever sent.
importScripts('lib.js');
const L = globalThis.CsdemoLib;
const ARM_MS = 3 * 60 * 1000;

async function getSettings() {
  return chrome.storage.local.get({ server: '', token: '', autoSend: false, cancelDownload: true });
}

function badge(text, color) {
  chrome.action.setBadgeText({ text });
  chrome.action.setBadgeBackgroundColor({ color });
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.type === 'csdemo-arm') {
    chrome.storage.session
      .set({ armed: { matchId: msg.matchId || null, tabId: sender.tab?.id ?? null, until: Date.now() + ARM_MS } })
      .then(() => reply({ ok: true }));
    return true;
  }
  return false;
});

async function notifyTab(tabId, ok, text) {
  if (tabId == null) return;
  try {
    await chrome.tabs.sendMessage(tabId, { type: 'csdemo-result', ok, text });
  } catch {
    /* tab gone */
  }
}

chrome.downloads.onCreated.addListener(async (item) => {
  const url = item.finalUrl || item.url;
  const { armed } = await chrome.storage.session.get({ armed: null });
  const s = await getSettings();
  if (!L.shouldSend(url, armed, s.autoSend, Date.now())) return;
  const server = L.normalizeServer(s.server);
  const tabId = armed?.tabId ?? null;
  if (!server || !s.token) {
    badge('SET', '#c62828');
    notifyTab(tabId, false, "csdemo kengaytmasi sozlanmagan: server manzili va tokenni kiriting (Options)");
    return;
  }
  await chrome.storage.session.remove('armed');
  if (s.cancelDownload) {
    try {
      await chrome.downloads.cancel(item.id);
      await chrome.downloads.erase({ id: item.id });
    } catch {
      /* already finished */
    }
  }
  const req = L.importRequest(server, s.token, url, armed?.matchId);
  try {
    const res = await fetch(req.url, req.init);
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      badge('OK', '#2e7d32');
      notifyTab(tabId, true, body.created === false ? "Bu o'yin allaqachon csdemo'da bor" : "Demo csdemo'ga yuborildi ✔");
    } else {
      badge(String(res.status), '#c62828');
      notifyTab(tabId, false, `csdemo xatosi: ${body.detail || res.status}`);
    }
  } catch (e) {
    badge('ERR', '#c62828');
    notifyTab(tabId, false, `csdemo serveriga ulanib bo'lmadi: ${e.message}`);
  }
});
