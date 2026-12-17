#!/usr/bin/env bash
# ⚠️  SUPPRESSION DÉFINITIVE : conteneurs + volumes (base PostgreSQL, Data Lake MinIO, MLflow, Grafana, Prometheus).
# Le fichier .env est conservé (option --env pour le supprimer aussi). Aucune action sans confirmation explicite.
set -euo pipefail
cd "$(dirname "$0")"; source scripts/lib.sh
check_docker
DEL_ENV=0; for a in "$@"; do [ "$a" = "--env" ] && DEL_ENV=1; done
title "Réinitialisation complète"
warn "Volumes qui seront SUPPRIMÉS :"
docker volume ls --filter label=com.docker.compose.project="$(project)" --format '      {{.Name}}'
warn "Cette opération est irréversible (historique d'ingestion, modèles, prévisions, expériences MLflow)."
if [ ! -t 0 ] && [ "${UDIP_RESET_CONFIRM:-}" != "SUPPRIMER" ]; then
  die "terminal non interactif : définir UDIP_RESET_CONFIRM=SUPPRIMER pour confirmer"
fi
if [ "${UDIP_RESET_CONFIRM:-}" != "SUPPRIMER" ]; then
  printf '  Tapez SUPPRIMER pour confirmer : '; read -r answer
  [ "$answer" = "SUPPRIMER" ] || die "annulé — rien n'a été supprimé"
fi
COMPOSE_PROFILES=mlops,observability docker compose down -v --remove-orphans
rm -f .udip_status.json
[ "$DEL_ENV" = 1 ] && rm -f .env && ok ".env supprimé"
ok "plateforme réinitialisée. Repartir de zéro : ./start.sh"
