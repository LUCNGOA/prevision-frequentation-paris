import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from udip.dashboard.common import BLUE, GREY, ago, empty_state, fmt_int, fmt_pct, icon, safe

st.title("Urban Data Intelligence Platform")
st.caption("Prévision à 7 jours de la fréquentation de sites urbains parisiens. Les comptages vélo de la Ville "
           "de Paris servent de **substitut** : ils ne mesurent ni les piétons ni une audience publicitaire.")

ov = safe("overview", default={})
if not ov:
    st.stop()
health = safe("service_health", default=[])
core = [s for s in health if s["service"] in ("postgres", "minio", "prefect")]
state = "🟢 Opérationnel" if all(s["status"] == "up" for s in core) and not ov.get("failed_runs_7d") else \
    ("🟠 Dégradé" if any(s["status"] == "up" for s in core) else "🔴 Hors service")

c = st.columns(5)
c[0].metric("Sites modélisés", fmt_int(ov.get("n_sites")), help=f"{fmt_int(ov.get('n_sites_total'))} sites connus")
c[1].metric("Sources réelles OK", f"{fmt_int(ov.get('n_sources_ok'))} / {fmt_int(ov.get('n_sources'))}")
c[2].metric("Dernière ingestion", ago(ov.get("last_ingestion")))
c[3].metric("Dernière prévision", ago(ov.get("last_forecast_at")),
            help=f"origine : {ov.get('last_forecast_origin')}")
c[4].metric("État général", state)

c = st.columns(5)
c[0].metric("Historique", f"{ov.get('first_observed_day')} → {ov.get('last_observed_day')}")
c[1].metric("Erreur du modèle (WAPE backtest)", fmt_pct(ov.get("production_wape")),
            delta=None if ov.get("production_wape") is None or ov.get("baseline_wape") is None else
            f"{float(ov['production_wape']) - float(ov['baseline_wape']):+.1f} pt vs meilleure référence",
            delta_color="inverse")
c[2].metric("Passages prévus (7 j, tous sites)", fmt_int(ov.get("next_7d_total")))
c[3].metric("Contrôles qualité", f"{fmt_int(ov.get('dq_fail'))} échec · {fmt_int(ov.get('dq_warn'))} alerte")
c[4].metric("Exécutions en échec (7 j)", fmt_int(ov.get("failed_runs_7d")))

st.subheader("Fréquentation observée et prévision du réseau")
net = safe("network_daily")
fc = safe("forecasts")
if net.empty:
    empty_state("Aucune donnée de fréquentation en base.")
else:
    net["day"] = pd.to_datetime(net["day"])
    recent = net[net["day"] >= net["day"].max() - pd.Timedelta(days=120)]
    fig = go.Figure()
    fig.add_scatter(x=recent["day"], y=recent["total"], name="Observé (sites valides)", line=dict(color=GREY))
    fig.add_scatter(x=recent["day"], y=recent["total"].rolling(7, min_periods=4).mean(), name="Moyenne 7 j",
                    line=dict(color=BLUE, width=2.5))
    if len(fc):
        f = fc.groupby("target_day")[["yhat", "yhat_lower", "yhat_upper"]].sum().reset_index()
        f["target_day"] = pd.to_datetime(f["target_day"])
        fig.add_scatter(x=f["target_day"], y=f["yhat_upper"], line=dict(width=0), showlegend=False, hoverinfo="skip")
        fig.add_scatter(x=f["target_day"], y=f["yhat_lower"], fill="tonexty", line=dict(width=0),
                        fillcolor="rgba(37,99,235,0.15)", name="Intervalle 80 %")
        fig.add_scatter(x=f["target_day"], y=f["yhat"], name="Prévision J+1..J+7", mode="lines+markers",
                        line=dict(color=BLUE, dash="dash"))
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=1.08),
                      yaxis_title="passages / jour (somme des sites)")
    st.plotly_chart(fig, use_container_width=True)
    st.caption("Total sur les sites avec une mesure valide ce jour-là (le nombre de sites peut varier). "
               "La source publie avec 2 à 4 jours de retard : l'origine de la prévision est le dernier jour observé.")

col1, col2 = st.columns(2)
with col1:
    st.subheader("Services")
    if health:
        st.dataframe(pd.DataFrame(health).assign(status=lambda d: d["status"].map(icon)), hide_index=True,
                     use_container_width=True)
with col2:
    st.subheader("Dernières alertes")
    al = safe("alerts", 8)
    if al.empty:
        st.success("Aucune alerte.")
    else:
        st.dataframe(al, hide_index=True, use_container_width=True)
st.caption(f"Modèle en production : `{ov.get('production_model') or 'aucun'}`")
