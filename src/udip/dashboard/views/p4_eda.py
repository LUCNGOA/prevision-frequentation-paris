import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from udip import db
from udip.dashboard.common import BLUE, empty_state, safe

st.title("Analyse exploratoire")
net = safe("network_daily")
if net.empty:
    empty_state("Pas encore de données.")
    st.stop()
net["day"] = pd.to_datetime(net["day"])
net["per_site"] = net["total"] / net["n_sites"]

st.subheader("Série temporelle et tendance")
net["moyenne 28 j"] = net["per_site"].rolling(28, min_periods=14).mean()
fig = px.line(net, x="day", y=["per_site", "moyenne 28 j"], color_discrete_sequence=["#cbd5e1", BLUE],
              labels={"value": "passages moyens par site et par jour", "day": "", "variable": ""})
fig.update_layout(height=340, margin=dict(t=10, b=10), legend=dict(orientation="h", y=1.1))
st.plotly_chart(fig, use_container_width=True)
st.caption("Moyenne par site (et non total) : le nombre de sites mesurés varie au fil du temps.")

c1, c2 = st.columns(2)
with c1:
    st.subheader("Saisonnalité hebdomadaire")
    d = net[~net["is_holiday"].fillna(False)]
    prof = d.groupby(d["day"].dt.day_of_week)["per_site"].mean()
    prof = (prof / prof.mean() * 100).rename(index=dict(enumerate(["lun", "mar", "mer", "jeu", "ven", "sam", "dim"])))
    st.plotly_chart(px.bar(prof, labels={"value": "indice (100 = moyenne)", "day": ""},
                           color_discrete_sequence=[BLUE]).update_layout(height=300, showlegend=False,
                                                                        margin=dict(t=10)), use_container_width=True)
with c2:
    st.subheader("Saisonnalité annuelle")
    m = net.groupby(net["day"].dt.to_period("M"))["per_site"].mean()
    m.index = m.index.to_timestamp()
    st.plotly_chart(px.bar(m, labels={"value": "moyenne par site", "day": ""}, color_discrete_sequence=[BLUE])
                    .update_layout(height=300, showlegend=False, margin=dict(t=10)), use_container_width=True)

st.subheader("Influence de la météo")
w = net.dropna(subset=["precipitation_sum", "temperature_mean"]).copy()
if len(w) > 30:
    # écart à l'attendu = rapport à la moyenne des 4 mêmes jours de semaine précédents (retire l'effet semaine)
    w = w.set_index("day").asfreq("D")
    ref = pd.concat([w["per_site"].shift(7 * k) for k in range(1, 5)], axis=1).mean(axis=1)
    w["écart à l'attendu (%)"] = (w["per_site"] / ref - 1) * 100
    w = w.dropna(subset=["écart à l'attendu (%)", "precipitation_sum"]).reset_index()
    w["pluie"] = pd.cut(w["precipitation_sum"], [-0.1, 0.5, 2, 5, 10, 200],
                        labels=["sec (<0,5 mm)", "0,5-2 mm", "2-5 mm", "5-10 mm", ">10 mm"])
    c1, c2 = st.columns(2)
    agg = w.groupby("pluie", observed=True)["écart à l'attendu (%)"].agg(["mean", "count"]).reset_index()
    c1.plotly_chart(px.bar(agg, x="pluie", y="mean", text="count", labels={"mean": "écart moyen à l'attendu (%)"},
                           color_discrete_sequence=[BLUE]).update_layout(height=320, margin=dict(t=10)),
                    use_container_width=True)
    c2.plotly_chart(px.scatter(w, x="temperature_mean", y="écart à l'attendu (%)", opacity=0.5,
                               labels={"temperature_mean": "température moyenne (°C, prévision archivée)"},
                               color_discrete_sequence=[BLUE]).update_layout(height=320, margin=dict(t=10)),
                    use_container_width=True)
    st.caption("Lecture : écart de la fréquentation du jour au niveau « attendu » (moyenne des 4 mêmes jours de "
               "semaine précédents). Le chiffre sur chaque barre est le nombre de jours.")
else:
    st.info("Météo pas encore disponible.")

st.subheader("Corrélations entre variables")
feats = db.read_df("""SELECT y, lag7, lag14, lag28, mean28, same_dow_mean4, temperature_mean, precipitation_sum,
                             wind_speed_max, cloud_cover_mean, is_holiday::int AS is_holiday,
                             is_school_holiday::int AS is_school_holiday, is_weekend::int AS is_weekend
                      FROM analytics.site_day_features WHERE y IS NOT NULL ORDER BY random() LIMIT 20000""")
if len(feats) > 100:
    corr = feats.astype(float).corr(method="spearman").round(2)
    st.plotly_chart(px.imshow(corr, color_continuous_scale="RdBu_r", zmin=-1, zmax=1, text_auto=True)
                    .update_layout(height=520, margin=dict(t=10)), use_container_width=True)
    st.caption("Corrélation de Spearman sur un échantillon de 20 000 sites-jours.")

st.subheader("Répartition géographique")
sites = safe("sites", True)
geo = sites.dropna(subset=["lat", "lon"]) if len(sites) else sites
if len(geo):
    geo = geo.assign(taille=np.sqrt(geo["mean_daily"].fillna(0).clip(lower=1)))
    fig = px.scatter_map(geo, lat="lat", lon="lon", size="taille", color="segment", hover_name="name",
                         hover_data={"mean_daily": ":.0f", "arrondissement": True, "taille": False}, zoom=11.2,
                         height=520, map_style="open-street-map")
    fig.update_layout(margin=dict(t=0, b=0, l=0, r=0))
    st.plotly_chart(fig, use_container_width=True)
    st.caption("Taille ∝ √(fréquentation moyenne) ; couleur = segment KMeans (profil hebdomadaire). "
               "Fond de carte © contributeurs OpenStreetMap.")

st.subheader("Anomalies détectées")
an = db.read_df("""SELECT f.day, f.site_id, s.name, f.footfall, f.anomaly_reason FROM ops.daily_footfall f
                   JOIN ref.sites s USING (site_id) WHERE f.is_anomaly ORDER BY f.day DESC LIMIT 300""")
if len(an):
    by = an.groupby([pd.to_datetime(an["day"]).dt.to_period("M").dt.to_timestamp(), "anomaly_reason"]).size() \
        .rename("n").reset_index()
    st.plotly_chart(px.bar(by, x="day", y="n", color="anomaly_reason").update_layout(height=280, margin=dict(t=10)),
                    use_container_width=True)
    st.dataframe(an.head(50), hide_index=True, use_container_width=True)
else:
    st.success("Aucune anomalie détectée.")
