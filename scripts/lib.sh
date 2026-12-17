#!/usr/bin/env bash
# Fonctions partagées par start.sh, stop.sh, status.sh, healthcheck.sh, reset.sh.

if [ -t 1 ]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; C=$'\e[36m'; N=$'\e[0m'; else B=; G=; Y=; R=; C=; N=; fi
title() { printf '\n%s== %s%s\n' "$B" "$1" "$N"; }
ok()    { printf '  %s✔%s %s\n' "$G" "$N" "$1"; }
info()  { printf '  %s•%s %s\n' "$C" "$N" "$1"; }
warn()  { printf '  %s!%s %s\n' "$Y" "$N" "$1"; }
die()   { printf '  %s✘ %s%s\n' "$R" "$1" "$N" >&2; exit 1; }
gib()   { awk -v b="$1" 'BEGIN { printf "%.1f", b/1024/1024/1024 }'; }

check_docker() {
  command -v docker >/dev/null 2>&1 || die "Docker n'est pas installé (https://docs.docker.com/get-docker/)"
  docker info >/dev/null 2>&1 || die "le démon Docker ne répond pas : lancez Docker Desktop puis relancez"
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 requis (commande 'docker compose')"
  local v; v=$(docker compose version --short | sed 's/^v//'); local major=${v%%.*}
  [ "${major:-0}" -ge 2 ] || die "Docker Compose ≥ 2 requis (trouvé $v)"
}

project() { echo "${COMPOSE_PROJECT_NAME:-udip}"; }

other_containers_mem_bytes() {
  # mémoire utilisée par les conteneurs qui n'appartiennent pas à ce projet
  docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' 2>/dev/null | awk -v p="$(project)" '
    $1 !~ ("^" p "-") { split($2, a, "/"); v=a[1]; u=v; gsub(/[0-9.]/, "", u); gsub(/[^0-9.]/, "", v);
      m = (u=="GiB") ? 1073741824 : (u=="MiB") ? 1048576 : (u=="KiB") ? 1024 : 1; s += v*m }
    END { printf "%d", s }'
}

rand_secret() { LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom 2>/dev/null | head -c 24 || openssl rand -hex 12; }

ensure_env() {
  if [ ! -f .env ]; then
    cp .env.example .env
    local tmp; tmp=$(mktemp)
    while IFS= read -r line; do
      if [[ "$line" == *=change-me ]]; then echo "${line%=change-me}=$(rand_secret)"; else echo "$line"; fi
    done < .env > "$tmp" && mv "$tmp" .env
    chmod 600 .env
    ok ".env créé depuis .env.example (secrets générés aléatoirement, fichier non versionné)"
  else
    ok ".env existant conservé"
  fi
}

set_env() {  # set_env KEY VALUE
  if grep -q "^$1=" .env; then sed -i.bak "s|^$1=.*|$1=$2|" .env && rm -f .env.bak; else echo "$1=$2" >> .env; fi
}

validate_env() {
  local missing=()
  for k in POSTGRES_PASSWORD MINIO_ROOT_PASSWORD GRAFANA_ADMIN_PASSWORD API_KEY POSTGRES_USER POSTGRES_DB; do
    local v; v=$(grep -E "^$k=" .env | head -1 | cut -d= -f2-)
    if [ -z "$v" ] || [ "$v" = "change-me" ]; then missing+=("$k"); fi
  done
  [ ${#missing[@]} -eq 0 ] || die "variables à définir dans .env : ${missing[*]}"
  local mp; mp=$(grep -E '^MINIO_ROOT_PASSWORD=' .env | cut -d= -f2-)
  [ ${#mp} -ge 8 ] || die "MINIO_ROOT_PASSWORD doit faire au moins 8 caractères"
  ok "variables d'environnement valides"
}

load_env() { set -a; . ./.env; set +a; }

check_ports() {
  local running; running=$(docker compose ps --status running --services 2>/dev/null || true)
  local pairs="postgres:${POSTGRES_HOST_PORT:-5433} minio:${MINIO_API_HOST_PORT:-9000} minio:${MINIO_CONSOLE_HOST_PORT:-9001} prefect-server:${PREFECT_HOST_PORT:-4200} api:${API_HOST_PORT:-8000} dashboard:${DASHBOARD_HOST_PORT:-8501}"
  [[ "${COMPOSE_PROFILES:-}" == *mlops* ]] && pairs="$pairs mlflow:${MLFLOW_HOST_PORT:-5050}"
  [[ "${COMPOSE_PROFILES:-}" == *observability* ]] && pairs="$pairs prometheus:${PROMETHEUS_HOST_PORT:-9090} grafana:${GRAFANA_HOST_PORT:-3000}"
  for p in $pairs; do
    local svc=${p%%:*} port=${p##*:}
    if echo "$running" | grep -qx "$svc"; then continue; fi
    if (exec 3<>/dev/tcp/127.0.0.1/"$port") 2>/dev/null; then
      die "port $port déjà utilisé (service $svc) : changez la variable *_HOST_PORT correspondante dans .env"
    fi
  done
  ok "ports libres"
}

wait_healthy() {  # wait_healthy service timeout_s
  local svc=$1 timeout=${2:-180} t=0 cid st
  while :; do
    cid=$(docker compose ps -q "$svc" 2>/dev/null)
    st=$( [ -n "$cid" ] && docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || echo "absent")
    [ "$st" = "healthy" ] && { ok "$svc prêt (${t}s)"; return 0; }
    [ "$st" = "exited" ] && { docker compose logs --tail=30 "$svc"; die "$svc s'est arrêté"; }
    [ "$t" -ge "$timeout" ] && { docker compose logs --tail=40 "$svc"; die "$svc pas prêt après ${timeout}s (état: $st)"; }
    sleep 3; t=$((t+3))
  done
}

print_urls() {
  local profiles=$1
  printf '\n%s╔══════════════════════════════════════════════════════════╗%s\n' "$B" "$N"
  printf '%s║          URBAN DATA INTELLIGENCE PLATFORM                ║%s\n' "$B" "$N"
  printf '%s╚══════════════════════════════════════════════════════════╝%s\n' "$B" "$N"
  printf '  %-12s http://localhost:%s\n' "Dashboard" "${DASHBOARD_HOST_PORT:-8501}"
  printf '  %-12s http://localhost:%s/docs\n' "API" "${API_HOST_PORT:-8000}"
  [[ "$profiles" == *mlops* ]] && printf '  %-12s http://localhost:%s\n' "MLflow" "${MLFLOW_HOST_PORT:-5050}"
  [[ "$profiles" == *observability* ]] && printf '  %-12s http://localhost:%s  (utilisateur %s, mot de passe dans .env)\n' "Grafana" "${GRAFANA_HOST_PORT:-3000}" "${GRAFANA_ADMIN_USER:-admin}"
  [[ "$profiles" == *observability* ]] && printf '  %-12s http://localhost:%s\n' "Prometheus" "${PROMETHEUS_HOST_PORT:-9090}"
  printf '  %-12s http://localhost:%s\n' "Prefect" "${PREFECT_HOST_PORT:-4200}"
  printf '  %-12s http://localhost:%s  (identifiants MINIO_ROOT_* dans .env)\n' "MinIO" "${MINIO_CONSOLE_HOST_PORT:-9001}"
  printf '  %-12s localhost:%s (base %s)\n\n' "PostgreSQL" "${POSTGRES_HOST_PORT:-5433}" "${POSTGRES_DB:-udip}"
}
