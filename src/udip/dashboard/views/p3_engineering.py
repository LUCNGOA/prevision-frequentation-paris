import pandas as pd
import streamlit as st

from udip import db, lake
from udip.dashboard.common import empty_state, icon, safe

st.title("Data engineering")

st.subheader("Architecture du pipeline")
st.graphviz_chart("""
digraph G { rankdir=LR; node [shape=box, style="rounded,filled", fillcolor="#eef2ff", fontname="Helvetica", fontsize=10];
  subgraph cluster_s { label="Sources publiques"; style=dashed; color="#9ca3af";
    m [label="Comptages vélo\\nParis (flux + archives)"]; w [label="Open-Meteo"]; c [label="Calendrier\\napi.gouv + Éducation"];
    e [label="Que faire à Paris"]; g [label="Géographie\\nParis / IDFM / Vélib'"]; }
  raw [label="MinIO raw/\\n(immuable, par lot)", fillcolor="#fef3c7"];
  proc [label="MinIO processed/\\n(Parquet, contrats)", fillcolor="#fef3c7"];
  pg [label="PostgreSQL\\nref · ops · analytics · ml · meta", fillcolor="#dcfce7"];
  dq [label="Contrôles qualité", fillcolor="#fee2e2"];
  feat [label="Features site × jour\\n+ MinIO curated/", fillcolor="#dcfce7"];
  ml [label="Backtest · sélection\\nMLflow", fillcolor="#e0e7ff"]; fc [label="Prévisions J+1..J+7"];
  api [label="FastAPI"]; ui [label="Streamlit"]; mon [label="Prometheus · Grafana"];
  {m w c e g} -> raw -> proc -> pg; pg -> dq; pg -> feat -> ml -> fc -> pg; pg -> api; pg -> ui; api -> mon;
  pf [label="Prefect\\n06:00 · 06:30 · 07:00 · lun 05:00", shape=note, fillcolor="#f3f4f6"]; pf -> raw [style=dotted];
}""")

st.subheader("Data Lake (MinIO)")
try:
    zones = lake.zone_summary()
    if zones.empty:
        empty_state("Aucun objet dans le Data Lake.")
    else:
        zones["Mo"] = (zones["bytes"] / 1e6).round(2)
        st.dataframe(zones.drop(columns=["bytes"]), hide_index=True, use_container_width=True)
        st.caption("raw/ conserve chaque réponse telle que reçue (jamais écrasée) ; processed/ et curated/ sont "
                   "recalculables à partir de raw/.")
except Exception as exc:
    st.error(f"MinIO injoignable : {exc}")

st.subheader("Données structurées (PostgreSQL)")
counts = db.read_df("""
  SELECT 'ref.sites' t, count(*) n FROM ref.sites UNION ALL SELECT 'ref.counters', count(*) FROM ref.counters
  UNION ALL SELECT 'ref.calendar_days', count(*) FROM ref.calendar_days
  UNION ALL SELECT 'ref.geographic_features', count(*) FROM ref.geographic_features
  UNION ALL SELECT 'ops.counter_daily', count(*) FROM ops.counter_daily
  UNION ALL SELECT 'ops.daily_footfall', count(*) FROM ops.daily_footfall
  UNION ALL SELECT 'ops.weather', count(*) FROM ops.weather UNION ALL SELECT 'ops.events', count(*) FROM ops.events
  UNION ALL SELECT 'ops.transport_stations', count(*) FROM ops.transport_stations
  UNION ALL SELECT 'analytics.site_day_features', count(*) FROM analytics.site_day_features
  UNION ALL SELECT 'ml.forecasts', count(*) FROM ml.forecasts""")
c1, c2 = st.columns([1, 2])
c1.dataframe(counts.rename(columns={"t": "table", "n": "lignes"}), hide_index=True, use_container_width=True)
with c2:
    tab = st.selectbox("Aperçu", ["ops.counter_daily (brut harmonisé)", "ops.daily_footfall (nettoyé)",
                                  "analytics.site_day_features (features)"])
    q = {"ops.counter_daily (brut harmonisé)": "SELECT * FROM ops.counter_daily ORDER BY day DESC LIMIT 200",
         "ops.daily_footfall (nettoyé)": "SELECT * FROM ops.daily_footfall ORDER BY day DESC LIMIT 200",
         "analytics.site_day_features (features)":
             "SELECT * FROM analytics.site_day_features WHERE y IS NOT NULL ORDER BY day DESC LIMIT 200"}[tab]
    st.dataframe(db.read_df(q), hide_index=True, use_container_width=True, height=300)

st.subheader("Nettoyage : jours écartés")
fl = db.read_df("""SELECT coalesce(anomaly_reason, CASE WHEN NOT is_complete THEN 'incomplete' END) reason,
                          count(*) n FROM ops.daily_footfall WHERE is_anomaly OR NOT is_complete GROUP BY 1""")
st.dataframe(fl, hide_index=True)
st.caption("Règles causales : un jour n'est jugé qu'à partir des 28 jours précédents (chute < 10 %, pic > 4× la "
           "médiane, canaux manquants, < 90 % des heures).")

st.subheader("Contrôles qualité (dernier résultat)")
dq = safe("data_quality", True)
if len(dq):
    s = dq["status"].value_counts()
    c = st.columns(3)
    for col, k in zip(c, ["pass", "warn", "fail"], strict=True):
        col.metric(icon(k), int(s.get(k, 0)))
    dq["status"] = dq["status"].map(icon)
    st.dataframe(dq.drop(columns=["details"]), hide_index=True, use_container_width=True)

st.subheader("Historique des traitements")
runs = safe("pipeline_runs", 30)
if len(runs):
    runs["status"] = runs["status"].map(icon)
    st.dataframe(runs[["started_at", "flow_name", "trigger", "status", "duration_s", "error"]], hide_index=True,
                 use_container_width=True)
_ = pd
