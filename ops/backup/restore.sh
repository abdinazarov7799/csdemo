#!/usr/bin/env bash
# Restore a csdemo Postgres backup made by backup.sh (pg_dump -Fc).
#
#   restore.sh [--yes] [--target-db NAME] [--jobs N] /backups/csdemo_YYYYMMDDTHHMMSS.dump
#   restore.sh --latest [--yes] ...      newest dump in $BACKUP_DIR
#
# The target database (default $PGDATABASE) is DROPPED and recreated, then the
# dump is loaded. Stop api, worker and bot first (see UYDA_ISHGA_TUSHIRISH.md):
#   docker compose stop api worker bot
#   docker compose run --rm backup /scripts/restore.sh --latest --yes
#   docker compose up -d
# The api migrates the restored schema to the current version when it starts.
# --target-db restores into another database instead (e.g. to test a backup).
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/backups}"
PREFIX="${BACKUP_PREFIX:-csdemo}"
yes=0; target="${PGDATABASE:-}"; jobs=2; file=""
while [ $# -gt 0 ]; do
    case "$1" in
        --yes|-y) yes=1 ;;
        --target-db) target="$2"; shift ;;
        --jobs|-j) jobs="$2"; shift ;;
        --latest) file="$(ls -1t "$BACKUP_DIR"/${PREFIX}_*.dump 2>/dev/null | head -n1 || true)"
                  [ -n "$file" ] || { echo "no ${PREFIX}_*.dump in $BACKUP_DIR" >&2; exit 1; } ;;
        -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
        *) file="$1" ;;
    esac
    shift
done
[ -n "$file" ] || { echo "usage: restore.sh [--yes] [--target-db NAME] (--latest | FILE)" >&2; exit 2; }
[ -f "$file" ] || { echo "not found: $file" >&2; exit 1; }
[ -n "$target" ] || { echo "no target database (set PGDATABASE or --target-db)" >&2; exit 2; }
owner="${RESTORE_OWNER:-${PGUSER:-postgres}}"

echo "restore: $file -> database '$target' on ${PGHOST:-local} (owner $owner)"
pg_restore --list "$file" > /dev/null   # readable custom-format dump?
if [ "$yes" != 1 ]; then
    read -r -p "Database '$target' will be DROPPED and replaced. Type its name to continue: " answer
    [ "$answer" = "$target" ] || { echo "aborted"; exit 1; }
fi

# Connect to the maintenance database for DROP/CREATE.
export PGDATABASE=postgres
dropdb --if-exists --force "$target"
createdb --owner="$owner" "$target"
pg_restore --dbname="$target" --no-owner --role="$owner" --exit-on-error --jobs="$jobs" "$file"
echo "restore: done. Tables:"
psql -d "$target" -Atc "SELECT count(*) || ' tables, ' || (SELECT count(*) FROM matches) || ' matches' FROM information_schema.tables WHERE table_schema = 'public'"
