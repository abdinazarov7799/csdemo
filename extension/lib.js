// Pure helpers shared by the content script, the service worker and the tests.
(function (root) {
  const ROOM_RE = /\/cs2\/room\/([0-9]+-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i;
  // FACEIT "Watch demo" hands out a presigned Backblaze B2 URL (~5 min) for
  // demos-*.backblaze.faceit-cdn.net/cs2/<id>.dem.zst; we accept both hosts.
  const DEMO_HOST_RE = /(^|\.)faceit-cdn\.net$|(^|\.)backblazeb2\.com$/i;
  const DEMO_PATH_RE = /\/cs2\/[\w.-]+\.dem(\.zst|\.gz|\.bz2)?$/i;
  const WATCH_TEXT_RE = /^(watch demo|download demo|demo|смотреть демо|скачать демо)$/i;

  function parseRoomId(url) {
    const m = ROOM_RE.exec(String(url || ''));
    return m ? m[1].toLowerCase() : null;
  }

  function isFaceitDemoUrl(url) {
    let u;
    try {
      u = new URL(url);
    } catch {
      return false;
    }
    return u.protocol === 'https:' && DEMO_HOST_RE.test(u.hostname) && DEMO_PATH_RE.test(u.pathname);
  }

  function normalizeServer(url) {
    let u;
    try {
      u = new URL(String(url || '').trim());
    } catch {
      return null;
    }
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return null;
    return u.origin;
  }

  /** FACEIT's own "Watch demo" button (text-based: their class names are hashed). */
  function findWatchDemoButton(doc) {
    const els = doc.querySelectorAll('button, a[role="button"], a');
    for (const el of els) {
      if (el.dataset && el.dataset.csdemo) continue;
      const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
      if (WATCH_TEXT_RE.test(text)) return el;
    }
    return null;
  }

  /** Request body for POST /api/imports/url */
  function importRequest(server, token, url, matchId) {
    return {
      url: `${server}/api/imports/url`,
      init: {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ url, source: 'faceit', faceit_match_id: matchId || null }),
      },
    };
  }

  /** Should this browser download be sent to csdemo? */
  function shouldSend(downloadUrl, armed, autoSend, now) {
    if (!isFaceitDemoUrl(downloadUrl)) return false;
    if (autoSend) return true;
    return Boolean(armed && armed.until > now);
  }

  const api = { parseRoomId, isFaceitDemoUrl, normalizeServer, findWatchDemoButton, importRequest, shouldSend };
  root.CsdemoLib = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
