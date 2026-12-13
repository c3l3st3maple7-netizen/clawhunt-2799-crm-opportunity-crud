#!/bin/sh
# Stop the cluster started by scripts/pg_start.sh and prove no postmaster survives.
set -eu
cd "$(dirname "$0")/.."

PGDATA=${PGDATA:-.pgdata}
BIN=${PG_BIN:-}
[ -n "$BIN" ] && BIN="$BIN/"
if [ -z "${PG_LIB:-}" ] && [ -d "$BIN../lib" ]; then
  PG_LIB="$BIN../lib"
fi
[ -n "${PG_LIB:-}" ] && export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

"${BIN}pg_ctl" -D "$PGDATA" -m fast -w -t 30 stop >/dev/null 2>&1 || true
if [ -f "$PGDATA/postmaster.pid" ]; then
  echo "postgres: postmaster.pid still present" >&2
  exit 1
fi
echo "postgres: stopped"
