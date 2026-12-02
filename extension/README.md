# csdemo import — browser extension (Chrome / Edge, Manifest V3)

Adds a **"csdemo'ga import"** button to FACEIT CS2 match rooms
(`https://www.faceit.com/<lang>/cs2/room/<match-id>`). One click sends the match demo to
your csdemo server, which downloads and parses it.

## How it works

FACEIT no longer exposes demo files publicly: the official *Downloads API* is granted per
application, and the website's "Watch demo" button runs a Cloudflare Turnstile check, then
calls `POST https://www.faceit.com/api/download/v2/demos/download-url` and receives a
presigned Backblaze B2 URL valid for ~5 minutes. Details and sources: `server/docs/steam-import.md`.

The extension therefore never calls FACEIT's internal API and never touches Turnstile:

1. our button tells the service worker "the next FACEIT demo download is for csdemo" (armed for 3 min)
   and presses FACEIT's own "Watch demo" button (if it can't find it, it asks you to press it);
2. the service worker sees the download start (`chrome.downloads.onCreated`), checks that the URL is
   an HTTPS FACEIT demo URL (`*.faceit-cdn.net` / `*.backblazeb2.com`, path `/cs2/<id>.dem.zst|gz`),
   cancels the browser download (optional) and sends the URL to `POST /api/imports/url` with your token;
3. the server re-validates the host (SSRF allowlist) and downloads the demo immediately.

Only FACEIT demo URLs are ever sent. Optional setting: send *every* FACEIT demo you download
(without pressing our button).

## Install (Load unpacked)

1. In csdemo open **Import** → *FACEIT — brauzer kengaytmasi* → **Yangi token yaratish**; copy the token.
2. Chrome: `chrome://extensions` (Edge: `edge://extensions`) → enable **Developer mode** →
   **Load unpacked** → select this `extension/` folder.
3. Extension **Details → Extension options**: enter the server address (e.g. your Cloudflare Tunnel
   URL `https://csdemo.example.uz`) and the token → **Saqlash** (Chrome asks for permission to
   access that one site) → **Ulanishni tekshirish** should say "Ulanish ishlayapti".
4. Open a finished FACEIT match room → **csdemo'ga import**. The badge shows `OK` and a toast
   confirms; the match appears in csdemo → Import tarixi.

## Tests

```
npm test   # node:test for lib.js + Playwright content-script test against test/fixtures/faceit-room.html
```

The Playwright test needs `playwright` (resolvable via `require`, or set `PLAYWRIGHT_MODULE`) and a
Chromium/Chrome (`CHROME_PATH`).
