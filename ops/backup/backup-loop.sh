#!/usr/bin/env bash
# Scheduler of the compose `backup` service: one backup per day at BACKUP_TIME
# (HH:MM, local time of TZ).
#
# Wall-clock polling instead of one long `sleep`: the home PC sleeps or is off
# at night, and a monotonic sleep would not count that time. A backup is due
# when the newest dump is older than the most recent BACKUP_TIME, so a backup
# missed while the PC was off runs right after the next start.
set -uo pipefail

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_TIME="${BACKUP_TIME:-04:00}"
PREFIX="${BACKUP_PREFIX:-csdemo}"
RETRY_MINUTES="${RETRY_MINUTES:-15}"
POLL_SECONDS="${POLL_SECONDS:-60}"
HERE="$(cd "$(dirname "$0")" && pwd)"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S %Z') backup: $*"; }

if ! [[ "$BACKUP_TIME" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]]; then
    log "invalid BACKUP_TIME '$BACKUP_TIME' (expected HH:MM)"
    exit 2
fi

last_slot() {  # epoch of the most recent BACKUP_TIME (today or yesterday)
    local now today
    now=$(date +%s)
    today=$(date -d "today $BACKUP_TIME" +%s)
    if [ "$today" -le "$now" ]; then echo "$today"; else date -d "yesterday $BACKUP_TIME" +%s; fi
}

newest_mtime() {
    local f
    f="$(ls -1t "$BACKUP_DIR"/${PREFIX}_*.dump 2>/dev/null | head -n1 || true)"
    if [ -n "$f" ]; then stat -c %Y "$f"; else echo 0; fi
}

mkdir -p "$BACKUP_DIR"
log "daily backup at $BACKUP_TIME ($(date +%Z), TZ=${TZ:-unset}) into $BACKUP_DIR, keep ${KEEP_DAYS:-14} days"
last_fail=0
while true; do
    slot=$(last_slot)
    if [ "$(newest_mtime)" -lt "$slot" ] && [ $(( $(date +%s) - last_fail )) -ge $(( RETRY_MINUTES * 60 )) ]; then
        if pg_isready -q -t 5; then
            if "$HERE/backup.sh"; then last_fail=0; else last_fail=$(date +%s); log "FAILED, retry in ${RETRY_MINUTES} min"; fi
        else
            log "database not reachable yet"
            last_fail=$(( $(date +%s) - RETRY_MINUTES * 60 + 30 ))  # retry in ~30 s
        fi
    fi
    sleep "$POLL_SECONDS"
done
