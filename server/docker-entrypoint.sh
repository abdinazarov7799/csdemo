#!/bin/sh
# Make the (possibly bind-mounted, root-owned) data dirs writable, then drop root.
set -e
DATA_DIR="${CSDEMO_DATA_DIR:-/data}"
if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR/uploads"
    chown -R csdemo:csdemo "$DATA_DIR"
    # Phase 2: archive/clip dirs usually live on the HDD (separate bind mounts).
    # Only the directory itself is chowned: a recursive chown over a large
    # archive would be slow, and files in it are created by this user anyway.
    for d in "$CSDEMO_DEMO_ARCHIVE_DIR" "$CSDEMO_CLIP_DIR"; do
        if [ -n "$d" ]; then
            mkdir -p "$d"
            chown csdemo:csdemo "$d" 2>/dev/null || true
        fi
    done
    exec setpriv --reuid=csdemo --regid=csdemo --init-groups "$@"
fi
exec "$@"
