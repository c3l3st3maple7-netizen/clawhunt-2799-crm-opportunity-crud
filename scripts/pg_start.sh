#!/bin/sh
# Start (and on first run initialise) the PostgreSQL 16 cluster this ticket's gate
# runs against. The DSN, port and password are configuration; only a throw-away
# local default is written here.
#
#   sh scripts/pg_start.sh                      # initdb once, then listen on 127.0.0.1:55807
#   PG_PORT=5433 PGDATA=/tmp/pg sh scripts/pg_start.sh
#
# Requires PostgreSQL 16 binaries (initdb, pg_ctl) on PATH, or PG_BIN=/path/to/bin.
# Some sandboxes run as a uid with no passwd entry, where initdb refuses to run;
# in that case PG_TEMPLATE=<clean PG16 data dir> is copied instead (a local
# workaround only; CI uses initdb or a service container).
set -eu
cd "$(dirname "$0")/.."

PGDATA=${PGDATA:-.pgdata}
mkdir -p "$PGDATA"
PGDATA=$(cd "$PGDATA" && pwd)
PORT=${PG_PORT:-55807}
DB=${PG_DB:-qa_2799}
DB_USER=${PG_USER:-postgres}
PASS=${PG_PASSWORD:-poc_local_pw}
SOCK=${PG_SOCK:-$PGDATA/sock}
BIN=${PG_BIN:-}
[ -n "$BIN" ] && BIN="$BIN/"
if [ -z "${PG_LIB:-}" ] && [ -d "$BIN../lib" ]; then
  PG_LIB="$BIN../lib"
fi
[ -n "${PG_LIB:-}" ] && export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  rm -rf "$PGDATA"
  mkdir -p "$PGDATA"
  if ! "${BIN}initdb" -D "$PGDATA" -U "$DB_USER" \
      --auth-local=trust --auth-host=scram-sha-256 \
      --encoding=UTF8 --locale=C >/dev/null 2>&1; then
    TEMPLATE=${PG_TEMPLATE:-}
    if [ -n "$TEMPLATE" ] && [ -s "$TEMPLATE/PG_VERSION" ]; then
      echo "initdb unavailable here; copying the clean cluster from PG_TEMPLATE" >&2
      rm -rf "$PGDATA"
      mkdir -p "$PGDATA"
      cp -a "$TEMPLATE/." "$PGDATA/"
    else
      echo "initdb failed. Install PostgreSQL 16 server binaries, or set" >&2
      echo "PG_TEMPLATE to a clean PG16 data directory to copy (sandbox workaround)." >&2
      exit 1
    fi
  fi
fi
chmod 700 "$PGDATA"
mkdir -p "$SOCK"

# Trust on the unix socket while the role password is (re)set, then SCRAM for TCP.
cat > "$PGDATA/pg_hba.conf" <<'HBA'
local   all             all                                     trust
host    all             all             127.0.0.1/32            trust
host    all             all             ::1/128                 trust
HBA

if "${BIN}pg_ctl" -D "$PGDATA" status >/dev/null 2>&1; then
  echo "postgres: already running on port $PORT"
else
  # A cluster killed with its shell can leave a stale pid file behind.
  rm -f "$PGDATA/postmaster.pid"
  "${BIN}pg_ctl" -D "$PGDATA" \
    -o "-p $PORT -k $SOCK -c listen_addresses=127.0.0.1 -c fsync=off \
        -c max_connections=100 -c password_encryption=scram-sha-256" \
    -l "$PGDATA/server.log" -w -t 60 start >/dev/null
fi

PGDATA="$PGDATA" SOCK="$SOCK" PORT="$PORT" DB="$DB" DB_USER="$DB_USER" PASS="$PASS" python3 - <<'PY'
import os

import psycopg
from psycopg import sql

sock, port = os.environ["SOCK"], os.environ["PORT"]
user, password, db = os.environ["DB_USER"], os.environ["PASS"], os.environ["DB"]
with psycopg.connect(host=sock, port=port, user=user, dbname="postgres", autocommit=True) as conn:
    conn.execute(sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(sql.Identifier(user), sql.Literal(password)))
    if not conn.execute("select 1 from pg_database where datname = %s", (db,)).fetchone():
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
PY

cat > "$PGDATA/pg_hba.conf" <<'HBA'
local   all             all                                     trust
host    all             all             127.0.0.1/32            scram-sha-256
host    all             all             ::1/128                 scram-sha-256
HBA
PGDATA="$PGDATA" SOCK="$SOCK" PORT="$PORT" DB_USER="$DB_USER" python3 - <<'PY'
import os

import psycopg

with psycopg.connect(
    host=os.environ["SOCK"], port=os.environ["PORT"], user=os.environ["DB_USER"],
    dbname="postgres", autocommit=True,
) as conn:
    conn.execute("SELECT pg_reload_conf()")
PY

# Prove a password-authenticated TCP connection works.
PGDATA="$PGDATA" PORT="$PORT" DB="$DB" DB_USER="$DB_USER" PASS="$PASS" python3 - <<'PY'
import os

import psycopg

with psycopg.connect(
    host="127.0.0.1", port=os.environ["PORT"], user=os.environ["DB_USER"],
    password=os.environ["PASS"], dbname=os.environ["DB"],
) as conn:
    print("postgres:", conn.execute("select version()").fetchone()[0])
PY
