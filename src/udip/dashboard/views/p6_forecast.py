import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from udip import repository
from udip.dashboard.common import BLUE, GREY, empty_state, fmt_int, safe

st.title("Prévisions à 7 jours")
fc = safe("forecasts")
if fc.empty:
    empty_state("Aucune prévision disponible.")
    st.stop()
sites = safe("sites", True)
names = dict(zip(sites["site_id"], sites["name"], strict=False))
order = fc.groupby("site_id")["yhat"].sum().sort_values(ascending=False).index.tolist()
sid = st.selectbox("Site", order, format_func=lambda s: f"{names.get(s, s)} ({s})")
f = fc[fc["site_id"] == sid].copy()
f["target_day"] = pd.to_datetime(f["target_day"])
origin = pd.Timestamp(f["origin_day"].iloc[0])

hist = repository.historical(sid, (origin - pd.Timedelta(days=90)).date(), None, 2000)
hist["day"] = pd.to_datetime(hist["day"])
hist = hist.sort_values("day")
past_fc = safe("backtest_predictions", repository.model_versions().query("status=='production'")["model_name"]
               .iloc[0]) if len(repository.model_versions().query("status=='production'")) else pd.DataFrame()

c = st.columns(4)
c[0].metric("Origine de la prévision", str(origin.date()), help="dernier jour observé (la source publie avec retard)")
c[1].metric("Total prévu sur 7 jours", fmt_int(f["yhat"].sum()))
last7 = hist[hist["day"] > origin - pd.Timedelta(days=7)]["footfall"].sum()
c[2].metric("7 derniers jours observés", fmt_int(last7),
            delta=None if not last7 else f"{(f['yhat'].sum() / last7 - 1) * 100:+.1f} % prévu vs observé")
c[3].metric("Modèle", f["model_version"].iloc[0].split("-", 1)[-1])

fig = go.Figure()
valid = hist[~hist["is_anomaly"] & hist["is_complete"]]
fig.add_scatter(x=valid["day"], y=valid["footfall"], name="Observé", line=dict(color=GREY))
bad = hist[hist["is_anomaly"] | ~hist["is_complete"]]
if len(bad):
    fig.add_scatter(x=bad["day"], y=bad["footfall"], mode="markers", name="Jour écarté (anomalie/incomplet)",
                    marker=dict(color="#f97316", symbol="x"))
if len(past_fc):
    b = past_fc[past_fc["site_id"] == sid].copy()
    b["day"] = pd.to_datetime(b["day"])
    fig.add_scatter(x=b["day"], y=b["y_pred"], name="Prévu à J-7 (backtest)", line=dict(color=BLUE, width=1),
                    opacity=0.6)
fig.add_scatter(x=f["target_day"], y=f["yhat_upper"], line=dict(width=0), showlegend=False, hoverinfo="skip")
fig.add_scatter(x=f["target_day"], y=f["yhat_lower"], fill="tonexty", fillcolor="rgba(37,99,235,0.15)",
                line=dict(width=0), name="Intervalle 80 %")
fig.add_scatter(x=f["target_day"], y=f["yhat"], name="Prévision", mode="lines+markers",
                line=dict(color=BLUE, width=3, dash="dash"))
if f["actual"].notna().any():
    fig.add_scatter(x=f["target_day"], y=f["actual"], name="Réel (déjà connu)", mode="markers",
                    marker=dict(color="black", size=8))
fig.add_vline(x=origin, line_dash="dot", line_color=GREY)
fig.update_layout(height=430, margin=dict(t=10, b=10), legend=dict(orientation="h", y=1.1),
                  yaxis_title="passages / jour")
st.plotly_chart(fig, use_container_width=True)

tab = f[["target_day", "horizon", "yhat", "yhat_lower", "yhat_upper", "actual", "weather_kind"]].copy()
tab["jour"] = tab["target_day"].dt.strftime("%a %d/%m")
st.dataframe(tab[["jour", "horizon", "yhat", "yhat_lower", "yhat_upper", "actual", "weather_kind"]].round(0),
             hide_index=True, use_container_width=True)
st.caption("Intervalle à 80 % empirique : quantiles 10 % et 90 % du rapport réel/prévu observés en backtest, par "
           "type de jour (semaine / week-end / férié). Ce n'est pas un intervalle probabiliste paramétrique. "
           "`weather_kind` indique la météo utilisée : prévision archivée (jours passés) ou prévision du jour.")

st.subheader("Tous les sites")
allf = fc.pivot_table(index="site_name", columns="target_day", values="yhat").round(0)
st.dataframe(allf, use_container_width=True, height=360)
