import pandas as pd
import plotly.express as px
import streamlit as st

from udip.config import get_settings
from udip.dashboard.common import empty_state, icon, safe

st.title("Monitoring des pipelines")
s = get_settings()
runs = safe("pipeline_runs", 300)
if runs.empty:
    empty_state("Aucune exécution enregistrée.")
    st.stop()
runs["started_at"] = pd.to_datetime(runs["started_at"])

recent = runs[runs["started_at"] > runs["started_at"].max() - pd.Timedelta(days=30)]
c = st.columns(4)
c[0].metric("Exécutions (30 j)", len(recent))
c[1].metric("Succès", int((recent["status"] == "success").sum()))
c[2].metric("Échecs", int((recent["status"] == "failed").sum()))
c[3].metric("Ignorées (idempotence)", int((recent["status"] == "skipped").sum()))

st.subheader("Dernières exécutions")
show = runs.head(60).assign(status=lambda d: d["status"].map(icon), duration_s=lambda d: d["duration_s"].round(1))
st.dataframe(show[["started_at", "flow_name", "trigger", "status", "duration_s", "run_key", "error"]],
             hide_index=True, use_container_width=True, height=320)

st.subheader("Durées")
ok = runs[runs["status"] == "success"]
if len(ok):
    st.plotly_chart(px.scatter(ok, x="started_at", y="duration_s", color="flow_name",
                               labels={"duration_s": "durée (s)", "started_at": ""})
                    .update_layout(height=300, margin=dict(t=10)), use_container_width=True)

st.subheader("Étapes d'une exécution")
sel = st.selectbox("Exécution", runs["run_id"].head(60), format_func=lambda r: (
    lambda x: f"{x['started_at']:%d/%m %H:%M} · {x['flow_name']} · {x['status']}")(
    runs.set_index("run_id").loc[r].to_dict() | {"started_at": runs.set_index("run_id").loc[r, "started_at"]}))
tasks = safe("task_runs", sel)
if len(tasks):
    st.dataframe(tasks.assign(status=tasks["status"].map(icon), duration_s=tasks["duration_s"].round(2)),
                 hide_index=True, use_container_width=True)
    st.caption("`attempts` > 1 : la tâche a été relancée automatiquement (retries Prefect : 2, délais 30 s puis 120 s).")

st.subheader("Prochaines exécutions planifiées")
sch = safe("prefect_schedule")
if len(sch):
    sch["expected_start_time"] = pd.to_datetime(sch["expected_start_time"]).dt.tz_convert(s.timezone)
    st.dataframe(sch[["deployment", "expected_start_time", "state"]], hide_index=True, use_container_width=True)
else:
    st.info("Planning Prefect indisponible (serveur Prefect arrêté ?).")
st.markdown(f"""
| Flow | Planification ({s.timezone}) |
|---|---|
| ingestion | `{s.schedule_ingest}` |
| préparation | `{s.schedule_prepare}` |
| prévision | `{s.schedule_forecast}` |
| entraînement | `{s.schedule_train}` |

Horaires modifiables dans `.env` (`SCHEDULE_*`). Au redémarrage, le worker rattrape les exécutions du jour manquées ;
une exécution déjà réussie (même clé) n'est jamais rejouée. Interface Prefect : http://localhost:4200
""")
