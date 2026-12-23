#!/usr/bin/env bash
# Testumgebung für die Integrationstests mit Podman: ein Pod mit PostgreSQL, Redis und zwei
# Open-WebUI-Replicas (gemeinsame Datenbank, Redis für Websockets und Rate-Limit).
#
#   OWUI_IMAGE=registry.intern/open-webui:v0.14.3 \
#   POSTGRES_IMAGE=registry.intern/postgres:16 REDIS_IMAGE=registry.intern/redis:7 \
#   tests/integration/podman_env.sh up
#   python tests/integration/run_integration.py --db-url postgresql://owui:owui@127.0.0.1:15432/owui
#   tests/integration/podman_env.sh down
#
# Nur für Testsysteme: Daten liegen in einem Volume, "down" löscht alles.
set -euo pipefail
POD=${POD:-wss-it}
OWUI_IMAGE=${OWUI_IMAGE:?OWUI_IMAGE setzen, z. B. registry.intern/open-webui:v0.14.3}
POSTGRES_IMAGE=${POSTGRES_IMAGE:-docker.io/library/postgres:16}
REDIS_IMAGE=${REDIS_IMAGE:-docker.io/library/redis:7}

common_env=(
  -e DATABASE_URL=postgresql://owui:owui@127.0.0.1:5432/owui
  -e REDIS_URL=redis://127.0.0.1:6379/0
  -e WEBSOCKET_MANAGER=redis -e ENABLE_WEBSOCKET_SUPPORT=true
  -e WEBUI_SECRET_KEY=wss-integration
  -e OFFLINE_MODE=true -e HF_HUB_OFFLINE=1 -e RAG_EMBEDDING_MODEL_AUTO_UPDATE=false
  -e ENABLE_OLLAMA_API=false -e ENABLE_OPENAI_API=false -e ENABLE_VERSION_UPDATE_CHECK=false
  -e ACCESS_TOKEN_MAX_AGE=4h  # Test-Clients melden sich einmal an, Standard sind 15 Minuten
)

wait_for() {  # URL
  for _ in $(seq 1 90); do curl -fsS "$1" >/dev/null 2>&1 && return 0; sleep 2; done
  echo "Timeout: $1" >&2; return 1
}

case "${1:-}" in
  up)
    podman pod create --name "$POD" -p 18081:8080 -p 18082:8081 -p 15432:5432
    podman run -d --pod "$POD" --name "$POD-db" -e POSTGRES_USER=owui -e POSTGRES_PASSWORD=owui -e POSTGRES_DB=owui \
      -v "$POD-pg:/var/lib/postgresql/data" "$POSTGRES_IMAGE"
    podman run -d --pod "$POD" --name "$POD-redis" "$REDIS_IMAGE"
    sleep 5
    # Replica A zuerst (führt die Migrationen von Open WebUI aus), dann B
    podman run -d --pod "$POD" --name "$POD-a" "${common_env[@]}" -e PORT=8080 "$OWUI_IMAGE"
    wait_for http://127.0.0.1:18081/health
    podman run -d --pod "$POD" --name "$POD-b" "${common_env[@]}" -e PORT=8081 "$OWUI_IMAGE"
    wait_for http://127.0.0.1:18082/health
    echo "bereit: A=http://127.0.0.1:18081 B=http://127.0.0.1:18082 DB=postgresql://owui:owui@127.0.0.1:15432/owui"
    ;;
  restart-b)
    podman restart "$POD-b" && wait_for http://127.0.0.1:18082/health
    ;;
  logs)
    podman logs "$POD-${2:-a}" 2>&1 | grep -i "self-service\|traceback" | tail -50
    ;;
  down)
    podman pod rm -f "$POD" || true
    podman volume rm -f "$POD-pg" || true
    ;;
  *)
    echo "Aufruf: $0 up|restart-b|logs [a|b]|down" >&2; exit 2
    ;;
esac
