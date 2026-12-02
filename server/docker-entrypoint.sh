#!/bin/sh
# Make the (possibly bind-mounted, root-owned) data dir writable, then drop root.
set -e
DATA_DIR="${CSDEMO_DATA_DIR:-/data}"
if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR/uploads"
    chown -R csdemo:csdemo "$DATA_DIR"
    exec setpriv --reuid=csdemo --regid=csdemo --init-groups "$@"
fi
exec "$@"
