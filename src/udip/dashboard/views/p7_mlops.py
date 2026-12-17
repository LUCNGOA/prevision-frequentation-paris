import pandas as pd
import requests
import streamlit as st

from udip.config import get_settings
from udip.dashboard.common import empty_state, fmt_pct, icon, safe

st.title("MLOps")
s = get_settings()

st.subheader("Registre des modèles (source de vérité : PostgreSQL)")
v = safe("model_versions")
if v.empty:
    empty_state("Aucun modèle entraîné.")
else:
    prod = v[v["status"] == "production"]
    if len(prod):
        p = prod.iloc[0]
        c = st.columns(4)
        c[0].metric("En production", p["model_name"])
        c[1].metric("WAPE backtest", fmt_pct(p["backtest_wape"]))
        c[2].metric("Meilleure référence", fmt_pct(p["baseline_wape"]))
        c[3].metric("Promu le", str(pd.Timestamp(p["promoted_at"]).strftime("%d/%m/%Y %H:%M")))
    show = v.assign(status=v["status"].map(icon))
    st.dataframe(show[["model_version", "status", "model_name", "backtest_wape", "baseline_wape", "backtest_bias",
                       "train_start", "train_end", "n_train_rows", "decision_reason", "mlflow_version"]],
                 hide_index=True, use_container_width=True)
    st.caption("Règle de promotion : le candidat doit battre la meilleure référence naïve et ne pas dégrader la "
               f"production de plus de {s.promotion_tolerance:.0%} ; sinon il est rejeté et la production est "
               "conservée.")

st.subheader("Historique des entraînements")
tr = safe("training_runs")
if len(tr):
    st.dataframe(tr.assign(status=tr["status"].map(icon)), hide_index=True, use_container_width=True)

st.subheader("Expériences MLflow")
uri = s.mlflow_tracking_uri
public = f"http://localhost:{__import__('os').getenv('MLFLOW_HOST_PORT', '5050')}"
try:
    exp = requests.get(f"{uri}/api/2.0/mlflow/experiments/get-by-name",
                       params={"experiment_name": "udip-footfall-forecast-7d"}, timeout=3).json()
    eid = exp["experiment"]["experiment_id"]
    runs = requests.post(f"{uri}/api/2.0/mlflow/runs/search", timeout=5,
                         json={"experiment_ids": [eid], "max_results": 200,
                               "order_by": ["attributes.start_time DESC"]}).json().get("runs", [])
    rows = []
    for r in runs:
        info, data = r["info"], r.get("data", {})
        params = {p["key"]: p["value"] for p in data.get("params", [])}
        mets = {m["key"]: m["value"] for m in data.get("metrics", [])}
        tags = {t["key"]: t["value"] for t in data.get("tags", [])}
        rows.append({"run": info.get("run_name"), "parent": tags.get("mlflow.parentRunId", "")[:8],
                     "modèle": params.get("model_name"), "wape": mets.get("wape"), "mae": mets.get("mae"),
                     "bias_pct": mets.get("bias_pct"), "début": pd.to_datetime(info["start_time"], unit="ms"),
                     "statut": info.get("status")})
    df = pd.DataFrame(rows)
    st.success(f"MLflow connecté — {len(df)} runs. Interface : {public}")
    st.dataframe(df, hide_index=True, use_container_width=True)
    mv = requests.get(f"{uri}/api/2.0/mlflow/model-versions/search", timeout=3,
                      params={"filter": "name='udip-footfall-7d'"}).json().get("model_versions", [])
    if mv:
        st.markdown("**Versions enregistrées (Model Registry `udip-footfall-7d`)**")
        st.dataframe(pd.DataFrame([{"version": m["version"], "run_id": m.get("run_id"), "aliases":
                                    ", ".join(m.get("aliases", [])), "créée": pd.to_datetime(
                                        int(m["creation_timestamp"]), unit="ms")} for m in mv]),
                     hide_index=True, use_container_width=True)
except Exception as exc:
    st.info(f"MLflow n'est pas démarré (profil `mlops`) ou injoignable : {type(exc).__name__}. Le registre "
            "PostgreSQL ci-dessus reste la référence. Lancer : `./start.sh --profile mlops`.")
