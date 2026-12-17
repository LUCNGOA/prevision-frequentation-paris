#!/usr/bin/env bash
# Rejoue l'analyse v0 (scripts d'origine, inchangés) sur l'instantané figé
# legacy/data/passages_quotidiens.csv et compare aux résultats publiés.
# Usage : ./legacy/reproduce.sh            (dans le conteneur ou un venv avec requirements/base.lock)
#         docker compose run --rm worker legacy/reproduce.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/data" "$WORK/outputs"
cp "$HERE/data/passages_quotidiens.csv" "$WORK/data/"
cp -R "$HERE/src" "$WORK/src"
cd "$WORK"
export PYTHONPATH=src MPLBACKEND=Agg
python src/explore.py   > explore.log
python src/model.py     > model.log
python - "$HERE/expected_results.csv" outputs/resultats_modeles.csv <<'PY'
import sys, pandas as pd
exp = pd.read_csv(sys.argv[1], index_col=0)
got = pd.read_csv(sys.argv[2], index_col=0)
got = got.loc[exp.index]
d_wape = (exp["WAPE"] - got["WAPE"]).abs().max()
d_mae = ((exp["MAE"] - got["MAE"]).abs() / exp["MAE"]).max()
print(got.round(3).to_string())
print(f"écart max WAPE : {d_wape:.4f} pt ; écart relatif max MAE : {d_mae:.2e}")
# tolérance : précision publiée (0,1 pt) bien couverte ; l'identité au bit près dépend des builds numpy/sklearn
sys.exit(0 if d_wape < 0.01 and d_mae < 1e-3 else 1)
PY
echo "OK : résultats v0 reproduits à l'identique."
