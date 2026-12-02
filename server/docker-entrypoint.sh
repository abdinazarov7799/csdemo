#!/bin/sh
# Container entrypoint for the api / worker / bot (same image).
#
# * As root (only the one-shot `volumes-init` compose service runs so): make the
#   bind-mounted data dirs writable for the unprivileged user, then continue as it.
# * CSDEMO_MIGRATE_ON_START=true (api service only): bring the database schema to
#   the newest Alembic migration before the server starts. Databases created by
#   the pre-Alembic create_all code are detected and stamped (csdemo/migrate.py).
#   The worker and the bot wait until the schema is current instead.
set -e
DATA_DIR="${CSDEMO_DATA_DIR:-/data}"
if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR/uploads"
    # Windows drive mounts (D:/...) ignore ownership: never fail on it.
    chown -R csdemo:csdemo "$DATA_DIR" 2>/dev/null || echo "entrypoint: could not chown $DATA_DIR (ok on Windows drive mounts)" >&2
    # Archive/clip dirs usually live on the HDD (separate bind mounts). Only the
    # directory itself is chowned: a recursive chown over a large archive would
    # be slow, and files in it are created by this user anyway.
    for d in "$CSDEMO_DEMO_ARCHIVE_DIR" "$CSDEMO_CLIP_DIR"; do
        if [ -n "$d" ]; then
            mkdir -p "$d"
            chown csdemo:csdemo "$d" 2>/dev/null || true
        fi
    done
    self="$0"
    [ -f "$self" ] || self="$(command -v "$0")"
    exec setpriv --reuid=csdemo --regid=csdemo --init-groups "$(readlink -f "$self")" "$@"
fi
if [ ! -w "$DATA_DIR" ]; then
    echo "entrypoint: $DATA_DIR is not writable by uid $(id -u); run 'docker compose up volumes-init' or chown it to 10001" >&2
fi
if [ "${CSDEMO_MIGRATE_ON_START:-false}" = "true" ]; then
    python -m csdemo.migrate
fi
exec "$@"
