#!/usr/bin/env bash
# =============================================================================
#  Urban Data Intelligence Platform — démarrage en une commande
#
#  ./start.sh                 profils choisis selon la mémoire Docker disponible
#  ./start.sh --core          PostgreSQL, MinIO, Prefect, worker, API, dashboard
#  ./start.sh --mlops         CORE + MLflow
#  ./start.sh --all           CORE + MLflow + Prometheus + Grafana
#  ./start.sh --demo          première initialisation en données SYNTHÉTIQUES (hors ligne)
#
#  Idempotent : un second lancement ne recrée rien et n'écrase aucune donnée.
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")"
source scripts/lib.sh

MODE="auto"; DEMO=0; NO_BUILD=0
for a in "$@"; do
  case "$a" in
    --core) MODE="core" ;; --mlops) MODE="mlops" ;; --all|--observability) MODE="all" ;;
    --demo) DEMO=1 ;; --no-build) NO_BUILD=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) die "option inconnue : $a (voir --help)" ;;
  esac
done
T0=$(date +%s)

title "1-3. Prérequis"
check_docker
ARCH=$(uname -m); OS=$(uname -s)
DOCKER_MEM=$(docker info --format '{{.MemTotal}}')
OTHER_MEM=$(other_containers_mem_bytes)
AVAIL=$(( DOCKER_MEM - OTHER_MEM ))
ok "Machine $OS/$ARCH · Docker $(docker version --format '{{.Server.Version}}') · Compose $(docker compose version --short)"
ok "Mémoire Docker $(gib "$DOCKER_MEM") Gio, utilisée par d'autres conteneurs $(gib "$OTHER_MEM") Gio → disponible ≈ $(gib "$AVAIL") Gio"
FREE_GB=$(df -Pk . | awk 'NR==2 {print int($4/1024/1024)}')
[ "$FREE_GB" -ge 5 ] || die "espace disque insuffisant : ${FREE_GB} Go libres (≥ 5 Go requis)"
ok "Disque : ${FREE_GB} Go libres"
if [ "$MODE" = "auto" ]; then
  if   [ "$AVAIL" -ge $((3500*1024*1024)) ]; then MODE="all"
  elif [ "$AVAIL" -ge $((2400*1024*1024)) ]; then MODE="mlops"
  else MODE="core"; fi
  ok "Profil choisi automatiquement : $MODE"
fi
case "$MODE" in
  core)  PROFILES="" ;;
  mlops) PROFILES="mlops" ;;
  all)   PROFILES="mlops,observability" ;;
esac
export COMPOSE_PROFILES="$PROFILES"
[ "$AVAIL" -ge $((1800*1024*1024)) ] || warn "moins de 1,8 Gio disponibles : risque d'arrêt mémoire pendant l'entraînement"

title "4-5. Configuration (.env)"
ensure_env
[ "$DEMO" = 1 ] && { set_env DATA_MODE demo; warn "DATA_MODE=demo : données SYNTHÉTIQUES"; }
validate_env
load_env
check_ports

title "6. Construction de l'image applicative"
if [ "$NO_BUILD" = 1 ] && docker image inspect "${UDIP_IMAGE:-udip-app:local}" >/dev/null 2>&1; then
  ok "image existante conservée (--no-build)"
else
  docker compose build --quiet worker && ok "image ${UDIP_IMAGE:-udip-app:local} prête"
fi

title "7. Démarrage de l'infrastructure"
INFRA="postgres minio prefect-server"
[[ "$PROFILES" == *mlops* ]] && INFRA="$INFRA mlflow"
docker compose up -d $INFRA
for s in $INFRA; do wait_healthy "$s" 240; done

title "8-13. Initialisation (migrations, buckets, sources) et pipeline"
info "Premier lancement : téléchargement des données publiques et entraînement (≈ 5 à 15 min)."
info "Lancements suivants : seules les étapes non encore faites aujourd'hui sont exécutées."
mkdir -p logs
set +e
docker compose run --rm --no-deps worker python -m udip.cli bootstrap 2>&1 | tee logs/bootstrap.log \
  | grep --line-buffered -E 'ingest source=|process source=|daily_footfall rebuilt|features rows|backtest fold|training done|forecasts version|quality checks|FAILED|Error' \
  | sed -E 's/^[0-9-]+ [0-9:,]+ [A-Z]+ [a-z_.]+ \| /    /'
RC=${PIPESTATUS[0]}
set -e
[ "$RC" -eq 0 ] || die "initialisation en échec (code $RC) : voir logs/bootstrap.log"
docker compose run --rm --no-deps worker python -m udip.cli status > .udip_status.json 2>/dev/null \
  || die "la base n'est pas lisible après l'initialisation (voir ./logs.sh worker)"
ok "état : $(python3 -c 'import json;d=json.load(open(".udip_status.json"));print(f"{d[\"eligible_sites\"]} sites, {d[\"daily_footfall_rows\"]} sites-jours, modèle {d[\"production_model\"]}, {d[\"forecast_rows\"]} prévisions")' 2>/dev/null || cat .udip_status.json)"

title "14-15. Démarrage des services applicatifs"
APPS="worker api dashboard"
[[ "$PROFILES" == *observability* ]] && APPS="$APPS prometheus grafana"
docker compose up -d $APPS
for s in $APPS; do wait_healthy "$s" 240; done
curl -fsS "http://127.0.0.1:${API_HOST_PORT:-8000}/health" >/dev/null && ok "API répond"
curl -fsS "http://127.0.0.1:${API_HOST_PORT:-8000}/forecasts" >/dev/null && ok "API : prévisions disponibles" \
  || warn "API : pas encore de prévision"
curl -fsS "http://127.0.0.1:${DASHBOARD_HOST_PORT:-8501}/_stcore/health" >/dev/null && ok "dashboard répond"

print_urls "$PROFILES"
ok "Démarré en $(( $(date +%s) - T0 )) s. Arrêt : ./stop.sh · État : ./status.sh · Journaux : ./logs.sh"
