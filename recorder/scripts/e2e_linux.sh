#!/usr/bin/env bash
# End-to-end run of the whole clip pipeline on Linux with the FakeRecorder:
#   upload demo -> parse (arq worker) -> highlights -> clip requests -> prepare (slots)
#   -> video queue -> recorder (fake backend) -> MP4 upload -> API done -> bot -> fake Telegram sendVideo
#
# Needs: a Postgres database, redis-server, ffmpeg/ffprobe, server/.venv and recorder/.venv.
#   E2E_DB_URL=postgresql+psycopg://csdemo:csdemo@localhost:5432/csdemo_phase2 \
#   E2E_DEMO=/path/to/demo.dem recorder/scripts/e2e_linux.sh
# Phase 5 (montage with music, full round, slow motion): E2E_DRIVER=e2e_montage.py
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
E2E="${E2E_DIR:-$(mktemp -d)}"
API_PORT="${E2E_API_PORT:-8102}"
REDIS_PORT="${E2E_REDIS_PORT:-6402}"
TG_PORT="${E2E_TG_PORT:-58103}"
DEMO="${E2E_DEMO:?set E2E_DEMO to a CS2 demo}"
DB_URL="${E2E_DB_URL:?set E2E_DB_URL}"
CLIPS="${E2E_CLIPS:-3}"
TOKEN="e2e-$(date +%s)"
REDIS_PASS="e2e-redis"
SPY="$ROOT/server/.venv/bin/python"
RPY="$ROOT/recorder/.venv/bin/python"
mkdir -p "$E2E/logs"
echo "e2e dir: $E2E"

pids=()
cleanup() {
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
  redis-cli -p "$REDIS_PORT" -a "$REDIS_PASS" --no-auth-warning shutdown nosave >/dev/null 2>&1 || true
}
trap cleanup EXIT

redis-server --port "$REDIS_PORT" --bind 127.0.0.1 --requirepass "$REDIS_PASS" --save "" --appendonly no \
  --dir "$E2E" --daemonize yes --logfile "$E2E/logs/redis.log"

export CSDEMO_DATABASE_URL="$DB_URL"
export CSDEMO_REDIS_URL="redis://:$REDIS_PASS@127.0.0.1:$REDIS_PORT/0"
export CSDEMO_DATA_DIR="$E2E/data"
export CSDEMO_DEMO_ARCHIVE_DIR="$E2E/hdd/archive"
export CSDEMO_CLIP_DIR="$E2E/hdd/clips"
export CSDEMO_RECORDER_TOKEN="$TOKEN"
export CSDEMO_AUTH_DISABLED=true
export CSDEMO_ADMIN_STEAMID=76561198000000001
export CSDEMO_CLIP_BATCH_DELAY_S=3
export CSDEMO_PUBLIC_URL="http://localhost:$API_PORT"
export TELEGRAM_BOT_TOKEN="123456:FAKE"
export TELEGRAM_API_BASE="http://127.0.0.1:$TG_PORT"

cd "$ROOT/server"
"$SPY" -m tests.fake_telegram --port "$TG_PORT" --log "$E2E/telegram_calls.json" >"$E2E/logs/telegram.log" 2>&1 & pids+=($!)
"$SPY" -m uvicorn csdemo.api.main:app --host 127.0.0.1 --port "$API_PORT" >"$E2E/logs/api.log" 2>&1 & pids+=($!)
.venv/bin/arq csdemo.worker.WorkerSettings >"$E2E/logs/worker.log" 2>&1 & pids+=($!)
"$SPY" -m csdemo.bot >"$E2E/logs/bot.log" 2>&1 & pids+=($!)

cd "$ROOT/recorder"
RECORDER_BACKEND=fake RECORDER_API_URL="http://127.0.0.1:$API_PORT" RECORDER_TOKEN="$TOKEN" \
RECORDER_REDIS_URL="redis://:$REDIS_PASS@127.0.0.1:$REDIS_PORT/0" RECORDER_ID=e2e-recorder \
RECORDER_WORK_DIR="$E2E/rec/work" RECORDER_DEMO_CACHE_DIR="$E2E/rec/demos" RECORDER_CLIP_DIR="$E2E/rec/clips" \
RECORDER_MIN_FREE_GB=1 RECORDER_FFMPEG_EXE=ffmpeg RECORDER_FFPROBE_EXE=ffprobe \
RECORDER_FAKE_MAX_SECONDS="${E2E_FAKE_MAX_SECONDS:-}" RECORDER_ENV_FILE=/dev/null \
  "$RPY" -m csdemo_recorder run >"$E2E/logs/recorder.log" 2>&1 & pids+=($!)

for i in $(seq 1 60); do curl -sf "http://127.0.0.1:$API_PORT/api/health" >/dev/null && break; sleep 0.5; done
E2E_DIR="$E2E" API="http://127.0.0.1:$API_PORT" TG="http://127.0.0.1:$TG_PORT" CLIPS="$CLIPS" DEMO="$DEMO" \
  "$SPY" "$ROOT/recorder/scripts/${E2E_DRIVER:-e2e_drive.py}"
if [ -n "${E2E_KEEP:-}" ]; then
  echo "E2E_KEEP: stack keeps running (API http://127.0.0.1:$API_PORT); stop with Ctrl+C / kill $$"
  wait
fi
