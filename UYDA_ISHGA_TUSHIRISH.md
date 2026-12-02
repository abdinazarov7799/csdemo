# csdemo — uyda ishga tushirish

Bu ro'yxat 1–5-bosqichlar kodini PC'da birinchi marta ishga tushirish va bulutda tekshirib bo'lmagan qismlarni sinash uchun. Batafsil qo'llanmalar: `recorder/README.md`, `server/docs/steam-import.md`, `extension/README.md`, `server/docs/radars.md`.

## 0. Kerakli dasturlar
- Windows 11, WSL2, Docker Desktop (WSL2 backend), Git.
- Recorder uchun (Windows'da native): Python 3.12, HLAE (advancedfx), FFmpeg (NVENC bilan), CS2 alohida Steam akkauntda.

## 1. Server (Docker)
1. `.env.example`'dan `.env` nusxa oling va to'ldiring. Eng kamida:
   - `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `RECORDER_TOKEN`, `CSDEMO_SESSION_SECRET`, `CSDEMO_SECRET_KEY` — uzun tasodifiy satrlar (PowerShell: `[guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')`).
   - `CSDEMO_ADMIN_STEAMID` — sizning SteamID64; `CSDEMO_ALLOWED_STEAMIDS` — siz va do'stlaringiz (vergul bilan).
   - HDD yo'llari: `CSDEMO_ARCHIVE_PATH`, `CSDEMO_CLIPS_PATH` (masalan `D:/csdemo/archive`, `D:/csdemo/clips`).
   - Birinchi sinovda Steam login'ni o'tkazib yuborish uchun `CSDEMO_AUTH_DISABLED=true` qo'yish mumkin. Internetga chiqarishdan oldin albatta `false` qiling.
2. `docker compose up -d --build`
3. Radar rasmlari (bir marta): `docker compose exec api python -m csdemo.maps fetch`
4. Brauzerda `http://localhost:8080` ochiladi.

## 2. 1-bosqich "tayyor" mezoni
- So'nggi Premier demongizni "Demo yuklash" orqali yuklang (demolar: `...\Counter-Strike Global Offensive\game\csgo\replays`).
- Saytdagi scoreboard o'yindagi scoreboard bilan mos kelishi kerak (K/D/A, ADR). Farq bo'lsa, demo va skrinshotni menga yuboring.
- Overtime'li o'yin va Nuke/Vertigo demosini ham bir marta yuklab ko'ring (bular bulutda haqiqiy demoda sinalmagan).

## 3. Recorder (2-bosqich) — Windows'da
`recorder/README.md` bo'yicha o'rnating, so'ng:
1. PowerShell: `Test-NetConnection localhost -Port 8000` va `-Port 6379` muvaffaqiyatli bo'lishi kerak.
2. Steam'da recorder akkauntiga o'ting, CS2'ni bir marta oynada ishga tushirib yoping.
3. `python -m csdemo_recorder preflight` — muammo yo'q va `encoder h264_nvenc` chiqishi kerak.
4. `python -m csdemo_recorder run`, keyin saytda highlight'da "Klip yozish". CS2 o'zi ochilishi, kerakli joyga o'tishi, o'yinchini kuzatishi va o'zi yopilishi kerak. MP4 "Kliplar"da ochilishi kerak.
5. Bitta demodan 3 ta klip navbatga qo'ying — hammasi bitta CS2 sessiyasida yozilishi kerak.
6. Xavfsizlik: CS2'ni o'zingiz oching va klip navbatga qo'ying — klip "kutmoqda" holatida turishi, o'yiningizga tegmasligi kerak.
7. Hech narsa yozilmasa: `game\csgo\console.log`da `execing csdemo_rec_` qatorlarini qidiring va menga yuboring.

## 4. Telegram
1. @BotFather'da bot yarating, tokenni `TELEGRAM_BOT_TOKEN`ga, bot username'ni `CSDEMO_TELEGRAM_BOT_USERNAME`ga yozing, `docker compose up -d`.
2. Saytda "Kliplar"dan ulash kodini oling, botga `/start <kod>` yuboring, klip yozing.
3. 50 MB'dan katta kliplar uchun: my.telegram.org'dan `TELEGRAM_API_ID`/`TELEGRAM_API_HASH` oling va `docker compose --profile tgapi up -d`.

## 5. Avto-import (3-bosqich)
- Steam: alohida bot akkaunt (asosiy akkaunt emas!), `STEAM_BOT_*`, `STEAM_WEB_API_KEY`, `STEAM_GC_TOKEN` ni to'ldiring. So'ng `docker compose exec steam-gc node src/cli.js resolve <share code>` (Steam Guard so'rasa: `... cli.js guard <KOD>`). Saytda "Import" sahifasida SteamID64, auth code va oxirgi share code'ni saqlang. Keyingi Premier o'yin 10–15 daqiqada o'zi paydo bo'lishi kerak.
- FACEIT: `extension/` papkasini Chrome/Edge'da "Load unpacked" qiling, "Import" sahifasida token yarating va kengaytma sozlamalariga yozing. FACEIT o'yin sahifasida "csdemo'ga import" tugmasi chiqadi.

## 6. Chuqur tahlil (4-bosqich)
- O'yin sahifasida "2D replay", "Issiqlik xaritasi", "Duellar", "Metrikalar" tablari; "O'yinchilar" sahifasida profil, rekordlar va xaritalar bo'yicha statistika.
- Aim metrikalari (time-to-damage, crosshair placement) taxminiy — Leetify bilan bir xil bo'lmaydi.

## 7. Montaj (5-bosqich)
- Kill-feed'da 5 ta killni belgilang → "Montaj" → 9:16, MP3 yuklang, bitta segmentga "Kill atrofida 0.5x", boshqasiga "Raqib POV" + X-ray → "Montajni yozish".
- Tekshiring: POV o'yinchining killari kill-feed'da ajratilganmi, X-ray ko'rinadimi, slow-motion silliqmi, 9:16 kadrda kill-feed burchagi to'g'ri tushganmi.

## 8. Internetga chiqarish (oxirida)
- Cloudflare Tunnel: `cloudflared` bilan `localhost:8080`ni domeningizga ulang.
- `.env`: `CSDEMO_PUBLIC_URL=https://<domen>`, `CSDEMO_COOKIE_SECURE=true`, `CSDEMO_AUTH_DISABLED=false`.
- Cloudflare bepul tarifda 100 MB'dan katta yuklashni o'tkazmaydi: katta demolarni uydan (localhost) yoki Tailscale orqali yuklang.
