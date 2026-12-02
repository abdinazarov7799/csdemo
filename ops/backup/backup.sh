#!/usr/bin/env bash
# One Postgres backup: pg_dump -Fc into $BACKUP_DIR/csdemo_<timestamp>.dump.
#
# Written to a hidden .partial file first, verified with pg_restore --list and
# only then renamed (atomic on the same filesystem), so a crash or a full disk
# never leaves a truncated file that looks like a valid backup. Afterwards
# backups older than KEEP_DAYS days are deleted (the newest one is always kept).
#
# Connection: the standard libpq variables PGHOST, PGPORT, PGUSER, PGPASSWORD,
# PGDATABASE (the compose `backup` service sets them).
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
PREFIX="${BACKUP_PREFIX:-csdemo}"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S %Z') backup: $*"; }

mkdir -p "$BACKUP_DIR"
ts="$(date +%Y%m%dT%H%M%S)"
final="$BACKUP_DIR/${PREFIX}_${ts}.dump"
tmp="$BACKUP_DIR/.${PREFIX}_${ts}.dump.partial"
trap 'rm -f "$tmp"' EXIT

log "dumping database ${PGDATABASE:-?} on ${PGHOST:-local} -> $final"
start=$(date +%s)
pg_dump --format=custom --compress=6 --no-password --file="$tmp"
# A custom-format dump with a readable table of contents is restorable.
pg_restore --list "$tmp" > /dev/null
sync "$tmp" 2>/dev/null || sync
mv -f "$tmp" "$final"
trap - EXIT
size=$(du -h "$final" | cut -f1)
log "ok: $(basename "$final") ($size, $(( $(date +%s) - start ))s)"

# Retention: delete dumps older than KEEP_DAYS days, never the newest one.
if [ "$KEEP_DAYS" -gt 0 ]; then
    newest="$(ls -1t "$BACKUP_DIR"/${PREFIX}_*.dump 2>/dev/null | head -n1 || true)"
    find "$BACKUP_DIR" -maxdepth 1 -type f -name "${PREFIX}_*.dump" -mtime "+$((KEEP_DAYS - 1))" -print |
        while read -r old; do
            if [ "$old" != "$newest" ]; then
                rm -f "$old" && log "retention: deleted $(basename "$old")"
            fi
        done
fi
# Leftovers of interrupted runs.
find "$BACKUP_DIR" -maxdepth 1 -type f -name ".${PREFIX}_*.dump.partial" -mmin +1440 -delete 2>/dev/null || true
