// Adds a "csdemo'ga import" button to FACEIT CS2 match rooms. Clicking it arms the
// service worker (which watches for the demo download) and presses FACEIT's own
// "Watch demo" button, so FACEIT's checks (Cloudflare Turnstile) run as usual.
(function () {
  const L = globalThis.CsdemoLib;
  const BTN_ID = 'csdemo-import-btn';

  function toast(text, ok = true) {
    let el = document.getElementById('csdemo-toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'csdemo-toast';
      el.style.cssText =
        'position:fixed;right:16px;bottom:72px;z-index:2147483647;max-width:340px;padding:10px 14px;' +
        'border-radius:8px;font:13px/1.4 system-ui,sans-serif;color:#fff;box-shadow:0 4px 16px rgba(0,0,0,.4)';
      document.body.appendChild(el);
    }
    el.style.background = ok ? '#2e7d32' : '#c62828';
    el.textContent = text;
    clearTimeout(el._t);
    el._t = setTimeout(() => el.remove(), 8000);
  }

  function send(msg) {
    try {
      return chrome.runtime.sendMessage(msg);
    } catch (e) {
      return Promise.reject(e);
    }
  }

  async function onClick(ev) {
    ev.preventDefault();
    ev.stopPropagation();
    const matchId = L.parseRoomId(location.href);
    await send({ type: 'csdemo-arm', matchId });
    const watch = L.findWatchDemoButton(document);
    if (watch) {
      toast("Demo havolasi olinmoqda… (FACEIT tekshiruvi chiqsa, uni o'ting)");
      watch.click();
    } else {
      toast("FACEIT'ning \"Watch demo\" tugmasini bosing — demo csdemo'ga yuboriladi", false);
    }
  }

  function makeButton() {
    const b = document.createElement('button');
    b.id = BTN_ID;
    b.type = 'button';
    b.dataset.csdemo = '1';
    b.textContent = "csdemo'ga import";
    b.style.cssText =
      'margin-left:8px;padding:8px 14px;border-radius:4px;border:0;background:#f0a92e;color:#1a1204;' +
      'font:600 13px system-ui,sans-serif;cursor:pointer;z-index:2147483646';
    b.addEventListener('click', onClick);
    return b;
  }

  function ensureButton() {
    const onRoom = Boolean(L.parseRoomId(location.href));
    const existing = document.getElementById(BTN_ID);
    if (!onRoom) {
      existing?.remove();
      return;
    }
    const watch = L.findWatchDemoButton(document);
    if (existing) {
      // move next to FACEIT's button once it renders
      if (watch && existing.previousElementSibling !== watch) {
        existing.style.position = '';
        watch.insertAdjacentElement('afterend', existing);
      }
      return;
    }
    const b = makeButton();
    if (watch) {
      watch.insertAdjacentElement('afterend', b);
    } else {
      b.style.position = 'fixed';
      b.style.right = '16px';
      b.style.bottom = '16px';
      document.body.appendChild(b);
    }
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === 'csdemo-result') toast(msg.text, msg.ok);
  });

  let pending = false;
  new MutationObserver(() => {
    if (pending) return;
    pending = true;
    setTimeout(() => {
      pending = false;
      ensureButton();
    }, 300);
  }).observe(document.documentElement, { childList: true, subtree: true });
  ensureButton();
})();
