#!/usr/bin/env bash
# Arrête tous les services (tous profils). Les données sont CONSERVÉES (volumes Docker nommés).
set -euo pipefail
cd "$(dirname "$0")"; source scripts/lib.sh
check_docker
title "Arrêt de la plateforme"
COMPOSE_PROFILES=mlops,observability docker compose down --remove-orphans
ok "services arrêtés — données conservées dans les volumes : $(docker volume ls -q --filter label=com.docker.compose.project="$(project)" | tr '\n' ' ')"
info "Relancer : ./start.sh · Supprimer définitivement les données : ./reset.sh"
