#!/usr/bin/env bash
# Redémarre la plateforme (arrêt sans perte de données puis ./start.sh avec les mêmes options).
set -euo pipefail
cd "$(dirname "$0")"
./stop.sh
exec ./start.sh --no-build "$@"
