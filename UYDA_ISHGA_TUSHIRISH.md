# csdemo — uyda ishga tushirish

Bu ro'yxat 1–5-bosqichlar kodini PC'da birinchi marta ishga tushirish va bulutda tekshirib bo'lmagan qismlarni sinash uchun. Batafsil qo'llanmalar: `recorder/README.md`, `server/docs/steam-import.md`, `extension/README.md`, `server/docs/radars.md`.

## 0. Kerakli dasturlar
- Windows 11, WSL2, Docker Desktop (WSL2 backend), Git.
- Recorder uchun (Windows'da native): Python 3.12, HLAE (advancedfx), FFmpeg (NVENC bilan), CS2 alohida Steam akkauntda.

## 1. Server (Docker)
1. `.env.example`'dan `.env` nusxa oling va to'ldiring. Eng kamida:
   - `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `RECORDER_TOKEN`, `CSDEMO_SESSION_SECRET`, `CSDEMO_SECRET_KEY` — uzun tasodifiy satrlar (PowerShell: `[guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')`).
   - `CSDEMO_ADMIN_STEAMID` — sizning SteamID64; `CSDEMO_ALLOWED_STEAMIDS` — siz va do'stlaringiz (vergul bilan).
   - HDD yo'llari: `CSDEMO_ARCHIVE_PATH`, `CSDEMO_CLIPS_PATH`, `CSDEMO_BACKUP_PATH` (masalan `D:/csdemo/archive`, `D:/csdemo/clips`, `D:/csdemo/backups`).
   - `STEAM_BOT_USERNAME` to'ldirilgan bo'lsa, `STEAM_GC_TOKEN` ham shart (aks holda steam-gc ishga tushmaydi).
   - Birinchi sinovda Steam login'ni o'tkazib yuborish uchun `CSDEMO_AUTH_DISABLED=true` qo'yish mumkin. Internetga chiqarishdan oldin albatta `false` qiling.
2. `docker compose up -d --build`
   - Avval bir martalik `volumes-init` xizmati papkalar egasini to'g'rilaydi (konteynerlar root emas, uid 10001 bo'lib ishlaydi) va tugaydi — `docker compose ps -a`da `Exited (0)` bo'lishi normal.
   - `api` ishga tushishda ma'lumotlar bazasi sxemasini o'zi yangilaydi (Alembic). Eski (create_all bilan yaratilgan) baza avtomatik aniqlanadi va "stamp" qilinadi — loglarda `stamping it at the baseline revision 0001` chiqadi. Tekshirish: `docker compose exec api python -m csdemo.migrate --check` → `current=0001 head=0001 drift=0`.
   - Agar `network ... incorrect config` xatosi chiqsa (tarmoq endi qat'iy subnet bilan): `docker compose down` va yana `docker compose up -d` (ma'lumotlar papkalarda, o'chmaydi). Subnet uy tarmog'i/VPN bilan to'qnashsa, `.env`da `CSDEMO_DOCKER_SUBNET` va `CSDEMO_WEB_IP`ni o'zgartiring.
   - Papka yozilmasa (`Permission denied` loglarda): WSL ichidagi yo'l bo'lsa `sudo chown -R 10001:10001 ./data`; `D:/...` kabi Windows disklarida egalik muhim emas.
3. Radar rasmlari (bir marta): `docker compose exec api python -m csdemo.maps fetch`
4. Brauzerda `http://localhost:8080` ochiladi. 8080 (sayt) va 8000 (API, recorder uchun) endi faqat shu PC'dan ochiladi (`127.0.0.1`), LAN'dan emas.
5. Holat sahifasi: admin bo'lib kirsangiz, menyuda **Holat** — baza, Redis, disklardagi bo'sh joy va oxirgi zaxira nusxa vaqti.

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

## 8. Zaxira nusxa (backup) va tiklash
`backup` xizmati har kuni `CSDEMO_BACKUP_TIME` (standart 04:00, `CSDEMO_TZ` bo'yicha) Postgres bazasini `pg_dump -Fc` bilan `CSDEMO_BACKUP_PATH`ga (HDD) yozadi: `csdemo_YYYYMMDDTHHMMSS.dump`. `CSDEMO_BACKUP_KEEP_DAYS` (14) kundan eskilari o'chiriladi. PC 04:00da o'chiq bo'lsa, keyingi yoqilishda darhol nusxa olinadi.
1. Birinchi `docker compose up -d`dan keyin: `docker compose logs backup` → `backup: ok: csdemo_....dump` qatori; fayl `D:\csdemo\backups`da ko'rinishi kerak. Holat sahifasida "Oxirgi zaxira nusxa" yashil bo'ladi.
2. Qo'lda nusxa olish: `docker compose exec backup /scripts/backup.sh`
3. **Tiklash** (bazani butunlay almashtiradi!):
   ```
   docker compose stop api worker bot
   docker compose exec backup /scripts/restore.sh --latest          # yoki aniq fayl: /backups/csdemo_20261201T040000.dump
   docker compose up -d
   ```
   Skript baza nomini yozishni so'raydi (tasdiq). `api` ishga tushganda sxemani kerakli versiyagacha o'zi yangilaydi.
4. Nusxani sinash (asosiy bazaga tegmasdan): `docker compose exec backup /scripts/restore.sh --latest --yes --target-db csdemo_restore_test`, keyin `docker compose exec postgres dropdb -U csdemo csdemo_restore_test`.
5. Nima zaxiralanmaydi: demo arxivi, kliplar va tahlil fayllari (`<CSDEMO_DEMO_PATH>/analytics`) — ular allaqachon HDD/diskda. Tahlil fayllari (2D replay, heatmap) faqat demo arxivda turgan muddatda (`CSDEMO_DEMO_RETENTION_DAYS`, 30 kun) qayta yaratilishi mumkin (`python -m csdemo.analytics`); undan eski o'yinlar uchun ularni o'zingiz HDD'ga nusxalab qo'ying, agar kerak bo'lsa.

## 9. Internetga chiqarish: Cloudflare Tunnel (oxirida)
Routerda port ochish shart emas — `cloudflared` faqat tashqariga ulanadi.
1. Domeningiz Cloudflare'da bo'lishi kerak (bepul tarif yetadi).
2. Cloudflare dashboard → **Networking → Tunnels** (eski interfeysda: Zero Trust → Networks → Tunnels) → **Create a tunnel** → nom bering (masalan `csdemo`) → **Create Tunnel**.
3. O'rnatish oynasida Docker buyrug'i ko'rsatiladi: `... tunnel run --token eyJ...`. `--token`dan keyingi uzun satrni `.env`dagi `CLOUDFLARE_TUNNEL_TOKEN=`ga yozing (buyruqni o'zi ishga tushirmang).
4. `docker compose --profile tunnel up -d` → dashboard'da tunnel holati **Healthy** bo'ladi.
5. Tunnel → **Routes** → **Add route** → **Published application**: Subdomain `cs` (masalan), Domain — domeningiz, **Service URL: `http://web:8081`** (8080 emas: 8081 faqat tunnel uchun, u yerda `X-Forwarded-Proto: https` ishonchli) → **Add route**.
6. `.env`: `CSDEMO_PUBLIC_URL=https://cs.<domen>`, `CSDEMO_COOKIE_SECURE=true`, `CSDEMO_AUTH_DISABLED=false`, so'ng `docker compose up -d`.
7. Tekshirish: telefonda (Wi-Fi o'chiq) `https://cs.<domen>` → "Steam orqali kirish" → qaytib kelganda kirgan bo'lasiz. Steam sahifasidagi qaytish manzili `https://` bilan boshlanishi kerak.
8. Katta demolar: Cloudflare bitta so'rovda 100 MB'dan ko'pini o'tkazmaydi, shuning uchun sayt demoni 50 MB bo'laklarda yuklaydi (tus). 300 MB demo yuklang; yarmida Wi-Fi'ni 10 soniya o'chirib yoqing — yuklash o'zi davom etishi kerak. Sahifani yangilab, o'sha faylni qayta tanlasangiz, to'xtagan joyidan davom etadi. Tugallanmagan yuklashlar 24 soatdan keyin o'chiriladi.
