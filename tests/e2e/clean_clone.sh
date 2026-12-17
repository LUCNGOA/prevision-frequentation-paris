#!/usr/bin/env bash
# Test e2e : clone propre → start → vérifs → stop → start (persistance, pas de doublons) → healthcheck.
# Usage : tests/e2e/clean_clone.sh [url_ou_chemin_du_dépôt] [branche]
set -euo pipefail
REPO="${1:-$(git rev-parse --show-toplevel)}"; BRANCH="${2:-feat/platform}"
DIR="$(mktemp -d)/udip-clone"; export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-udipe2e}"
git clone -q --branch "$BRANCH" "$REPO" "$DIR"; cd "$DIR"
q() { docker compose exec -T postgres psql -U udip -d udip -Atc "$1"; }
snapshot() {
  q "select (select count(*) from ops.daily_footfall)||'|'||(select count(*) from ops.counter_daily)||'|'||
            (select count(*) from ref.sites)||'|'||(select count(*) from ml.model_versions)||'|'||
            (select count(*) from meta.ingestion_history where status='success')"
}
dups() {
  q "select (select count(*) from (select site_id, day from ops.daily_footfall group by 1,2 having count(*)>1) a)
          + (select count(*) from (select counter_id, day, source_id from ops.counter_daily group by 1,2,3 having count(*)>1) b)
          + (select count(*) from (select content_hash from meta.ingestion_history where status='success'
                                   group by 1, source_id, dataset having count(*)>1) c)"
}
echo "== 1er démarrage ($DIR)"; ./start.sh
./healthcheck.sh
S1=$(snapshot); echo "état 1 : $S1 (footfall|counter_daily|sites|modèles|lots)"
[ "$(echo "$S1" | cut -d'|' -f1)" -gt 0 ] || { echo "ÉCHEC : aucune donnée"; exit 1; }
curl -fsS "http://localhost:${API_HOST_PORT:-8000}/forecasts" >/dev/null && echo "prévisions servies par l'API"
echo "== arrêt puis 2e démarrage"; ./stop.sh; ./start.sh
S2=$(snapshot); D=$(dups); echo "état 2 : $S2 ; doublons : $D"
[ "$(echo "$S2" | cut -d'|' -f1)" -ge "$(echo "$S1" | cut -d'|' -f1)" ] || { echo "ÉCHEC : données perdues"; exit 1; }
[ "$D" = "0" ] || { echo "ÉCHEC : doublons"; exit 1; }
./healthcheck.sh
echo "E2E OK — persistance vérifiée, aucun doublon. Nettoyage : (cd $DIR && UDIP_RESET_CONFIRM=SUPPRIMER ./reset.sh)"
