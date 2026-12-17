#!/usr/bin/env bash
# État des conteneurs, de la santé applicative et des volumes de données.
set -euo pipefail
cd "$(dirname "$0")"; source scripts/lib.sh
check_docker
title "Conteneurs"
COMPOSE_PROFILES=mlops,observability docker compose ps --format 'table {{.Service}}\t{{.Status}}\t{{.Ports}}'
title "Mémoire"
docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}' $(docker ps -q --filter label=com.docker.compose.project="$(project)") 2>/dev/null || true
title "Données"
if docker compose ps --status running --services | grep -qx api; then
  docker compose exec -T api python -m udip.cli status
else
  warn "API arrêtée : ./start.sh"
fi
title "Volumes persistants"
docker volume ls --filter label=com.docker.compose.project="$(project)" --format '  {{.Name}}'
