#!/usr/bin/env bash
# Journaux : ./logs.sh [service…] [--no-follow]   ex. ./logs.sh worker   ./logs.sh api dashboard
set -euo pipefail
cd "$(dirname "$0")"
FOLLOW="-f"; SERVICES=()
for a in "$@"; do [ "$a" = "--no-follow" ] && FOLLOW="" || SERVICES+=("$a"); done
COMPOSE_PROFILES=mlops,observability exec docker compose logs $FOLLOW --tail=200 ${SERVICES[@]+"${SERVICES[@]}"}
