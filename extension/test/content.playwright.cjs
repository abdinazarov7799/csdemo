// Content-script test: serve the fixture under a FACEIT-like room URL (request routing),
// inject lib.js + content.js with a stubbed chrome.* API, check the button and its click.
// Run: node test/content.playwright.cjs   (needs playwright; CHROME_PATH optional)
const path = require('node:path');
const fs = require('node:fs');
const assert = require('node:assert/strict');
let playwright;
try {
  playwright = require('playwright');
} catch {
  playwright = require(process.env.PLAYWRIGHT_MODULE || '/opt/node22/lib/node_modules/playwright');
}

const ROOM = '1-0123abcd-0123-4567-89ab-0123456789ab';
const dir = path.join(__dirname, '..');
const read = (f) => fs.readFileSync(path.join(dir, f), 'utf8');

const chromeStub = `
  window.__sent = [];
  window.__listeners = [];
  window.chrome = { runtime: {
    sendMessage: (m) => { window.__sent.push(m); return Promise.resolve({ ok: true }); },
    onMessage: { addListener: (fn) => window.__listeners.push(fn) },
  } };`;

(async () => {
  const browser = await playwright.chromium.launch({
    executablePath: process.env.CHROME_PATH || (fs.existsSync('/usr/bin/google-chrome') ? '/usr/bin/google-chrome' : undefined),
  });
  const page = await browser.newPage();
  await page.route('https://www.faceit.com/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: read('test/fixtures/faceit-room.html') }),
  );
  await page.addInitScript(chromeStub);
  await page.goto(`https://www.faceit.com/en/cs2/room/${ROOM}`);
  await page.addScriptTag({ content: read('lib.js') });
  await page.addScriptTag({ content: read('content.js') });

  // 1. button appears, then moves next to FACEIT's late-rendered "Watch demo" button
  await page.waitForSelector('#csdemo-import-btn');
  await page.waitForFunction(() => {
    const b = document.getElementById('csdemo-import-btn');
    return b && b.previousElementSibling === CsdemoLib.findWatchDemoButton(document) && b.previousElementSibling !== null;
  });
  assert.equal(await page.textContent('#csdemo-import-btn'), "csdemo'ga import");
  assert.equal(await page.locator('#csdemo-import-btn').count(), 1);

  // 2. click: arms the service worker with the room id and presses "Watch demo"
  await page.click('#csdemo-import-btn');
  await page.waitForFunction(() => window.watchClicks === 1);
  const sent = await page.evaluate(() => window.__sent);
  assert.deepEqual(sent, [{ type: 'csdemo-arm', matchId: ROOM }]);

  // 3. result message from the service worker is shown as a toast
  await page.evaluate(() => window.__listeners.forEach((fn) => fn({ type: 'csdemo-result', ok: true, text: 'Demo yuborildi' })));
  assert.equal(await page.textContent('#csdemo-toast'), 'Demo yuborildi');

  // 4. not a room page -> no button
  const p2 = await browser.newPage();
  await p2.route('https://www.faceit.com/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: read('test/fixtures/faceit-room.html') }),
  );
  await p2.addInitScript(chromeStub);
  await p2.goto('https://www.faceit.com/en/players/someone');
  await p2.addScriptTag({ content: read('lib.js') });
  await p2.addScriptTag({ content: read('content.js') });
  await p2.waitForTimeout(1000);
  assert.equal(await p2.locator('#csdemo-import-btn').count(), 0);

  await browser.close();
  console.log('content script: all checks passed');
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
