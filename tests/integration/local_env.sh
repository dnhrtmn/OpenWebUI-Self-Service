#!/usr/bin/env bash
# Testumgebung ohne Container: Open WebUI per pip (Python 3.11/3.12), lokales PostgreSQL und Redis.
# So laufen die Integrationstests im Repository. Voraussetzungen: uv, PostgreSQL-Binaries, redis-server.
#
#   OWUI_VERSION=0.14.0 tests/integration/local_env.sh up
#   ~/wss-it/venv/bin/python tests/integration/run_integration.py --db-url postgresql://postgres@127.0.0.1:55432/owui
#   tests/integration/local_env.sh down
set -euo pipefail
OWUI_VERSION=${OWUI_VERSION:-0.14.0}
BASE=${BASE:-$HOME/wss-it}
PGBIN=${PGBIN:-$(ls -d /usr/lib/postgresql/*/bin | tail -1)}
mkdir -p "$BASE"

env_vars() {
  export DATABASE_URL=postgresql://postgres@127.0.0.1:55432/owui REDIS_URL=redis://127.0.0.1:56379/0
  export WEBSOCKET_MANAGER=redis ENABLE_WEBSOCKET_SUPPORT=true WEBUI_SECRET_KEY=wss-integration
  export OFFLINE_MODE=true HF_HUB_OFFLINE=1 RAG_EMBEDDING_MODEL_AUTO_UPDATE=false RAG_EMBEDDING_ENGINE=openai
  export RAG_OPENAI_API_BASE_URL=http://127.0.0.1:9/v1 ENABLE_OLLAMA_API=false ENABLE_OPENAI_API=false
  export ENABLE_VERSION_UPDATE_CHECK=false ENV=prod
  # ab 0.14.2: Tokens der Test-Clients (Anmeldung per API) gelten sonst nur 15 Minuten; ältere Versionen ignorieren das
  export ACCESS_TOKEN_MAX_AGE=${ACCESS_TOKEN_MAX_AGE:-4h}
}

replica() {  # A|B Port
  env_vars; export DATA_DIR="$BASE/data$1"; mkdir -p "$DATA_DIR"; export STATIC_DIR="$DATA_DIR/static"  # je Replica, wie in Containern
  nohup "$BASE/venv/bin/open-webui" serve --host 127.0.0.1 --port "$2" > "$BASE/owui$1.log" 2>&1 &
  echo $! > "$BASE/owui$1.pid"
  for _ in $(seq 1 90); do curl -fsS "http://127.0.0.1:$2/health" >/dev/null 2>&1 && return 0; sleep 2; done
  echo "Replica $1 startet nicht, siehe $BASE/owui$1.log" >&2; return 1
}

case "${1:-}" in
  up)
    [ -x "$BASE/venv/bin/open-webui" ] || {
      uv venv -p 3.12 "$BASE/venv"
      uv pip install -p "$BASE/venv" "open-webui==$OWUI_VERSION" psycopg2-binary "psycopg[binary]" httpx
    }
    if [ ! -d "$BASE/pgdata" ]; then
      mkdir -p "$BASE/pgdata"; chown postgres "$BASE/pgdata" 2>/dev/null || true
      su postgres -c "$PGBIN/initdb -D $BASE/pgdata -A trust -U postgres" >/dev/null
    fi
    touch "$BASE/pg.log"; chown postgres "$BASE/pg.log" 2>/dev/null || true
    su postgres -c "$PGBIN/pg_ctl -D $BASE/pgdata -l $BASE/pg.log -o '-p 55432 -k /tmp' -w start"
    psql -h /tmp -p 55432 -U postgres -tc "select 1 from pg_database where datname='owui'" | grep -q 1 \
      || psql -h /tmp -p 55432 -U postgres -c "create database owui"
    redis-server --port 56379 --daemonize yes --save ""
    replica A 18081 && replica B 18082
    echo "bereit: A=http://127.0.0.1:18081 B=http://127.0.0.1:18082"
    ;;
  down)
    for r in A B; do [ -f "$BASE/owui$r.pid" ] && kill "$(cat "$BASE/owui$r.pid")" 2>/dev/null || true; done
    redis-cli -p 56379 shutdown nosave 2>/dev/null || true
    su postgres -c "$PGBIN/pg_ctl -D $BASE/pgdata stop" 2>/dev/null || true
    ;;
  *)
    echo "Aufruf: $0 up|down" >&2; exit 2
    ;;
esac
