#!/usr/bin/env bash
# Vérifie chaque service démarré ; code de sortie ≠ 0 si un service CORE est en échec.
set -uo pipefail
cd "$(dirname "$0")"; source scripts/lib.sh
[ -f .env ] && load_env
FAIL=0
probe() {  # probe nom url obligatoire(0/1)
  if curl -fsS -m 5 "$2" >/dev/null 2>&1; then ok "$1  $2"
  elif [ "$3" = 1 ]; then printf '  %s✘%s %s  %s\n' "$R" "$N" "$1" "$2"; FAIL=1
  else info "$1 non démarré (profil optionnel)"; fi
}
title "Santé des services"
docker compose exec -T postgres pg_isready -q -U "${POSTGRES_USER:-udip}" && ok "postgres  pg_isready" || { printf '  ✘ postgres\n'; FAIL=1; }
probe "minio     " "http://127.0.0.1:${MINIO_API_HOST_PORT:-9000}/minio/health/live" 1
probe "prefect   " "http://127.0.0.1:${PREFECT_HOST_PORT:-4200}/api/health" 1
probe "api       " "http://127.0.0.1:${API_HOST_PORT:-8000}/health" 1
probe "dashboard " "http://127.0.0.1:${DASHBOARD_HOST_PORT:-8501}/_stcore/health" 1
probe "mlflow    " "http://127.0.0.1:${MLFLOW_HOST_PORT:-5050}/health" 0
probe "prometheus" "http://127.0.0.1:${PROMETHEUS_HOST_PORT:-9090}/-/ready" 0
probe "grafana   " "http://127.0.0.1:${GRAFANA_HOST_PORT:-3000}/api/health" 0
title "Données"
curl -fsS -m 10 "http://127.0.0.1:${API_HOST_PORT:-8000}/overview" 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin)
for k in ("n_sites","last_observed_day","last_ingestion","production_model","production_wape","last_forecast_origin","dq_fail"):
    print(f"  {k:22} {d.get(k)}")' || { warn "API indisponible"; FAIL=1; }
exit $FAIL
