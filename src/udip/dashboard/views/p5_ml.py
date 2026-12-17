import pandas as pd
import plotly.express as px
import streamlit as st

from udip.dashboard.common import BLUE, GREY, MODEL_LABELS, empty_state, fmt_pct, safe

st.title("Machine learning")
st.caption("Tâche : prévoir la fréquentation quotidienne de chaque site 7 jours à l'avance (régression). "
           "Validation : backtest à origine glissante, chaque jour test prévu avec l'information disponible 7 jours "
           "avant ; toutes les méthodes sont comparées sur exactement les mêmes sites-jours.")

g = safe("backtest_metrics", None, "global")
if g.empty:
    empty_state("Aucun entraînement terminé.")
    st.stop()
versions = safe("model_versions")
prod = versions[versions["status"] == "production"]
g = g.assign(modèle=g["model_name"].map(MODEL_LABELS).fillna(g["model_name"]),
             type=g["model_name"].map(lambda n: "référence" if n in ("naive_lag7", "seasonal_mean4", "mean28")
                                      else "modèle appris")).sort_values("wape")

c = st.columns(4)
best = g.iloc[0]
base = g[g["type"] == "référence"].iloc[0]
c[0].metric("Meilleur modèle (backtest)", MODEL_LABELS.get(best["model_name"], best["model_name"]))
c[1].metric("WAPE", fmt_pct(best["wape"]), f"{best['wape'] - base['wape']:+.2f} pt vs meilleure référence",
            delta_color="inverse")
c[2].metric("Biais", fmt_pct(best["bias_pct"], 2))
c[3].metric("Sites-jours évalués", f"{int(best['n']):,}".replace(",", " "))

st.subheader("Comparaison des modèles")
fig = px.bar(g, x="wape", y="modèle", color="type", orientation="h", text=g["wape"].map(lambda v: f"{v:.1f} %"),
             color_discrete_map={"référence": GREY, "modèle appris": BLUE},
             labels={"wape": "WAPE (%) — plus bas = mieux", "modèle": ""})
fig.update_layout(height=360, yaxis={"categoryorder": "total descending"}, margin=dict(t=10))
st.plotly_chart(fig, use_container_width=True)
st.dataframe(g[["modèle", "type", "wape", "mae", "rmse", "bias_pct", "n"]].round(2), hide_index=True,
             use_container_width=True)

st.subheader("Performance par période et par type de jour")
c1, c2 = st.columns(2)
for col, scope, title in ((c1, "day_type", "par type de jour"), (c2, "fold", "par pli temporel")):
    d = safe("backtest_metrics", None, scope)
    d = d[d["model_name"].isin([best["model_name"], base["model_name"]])]
    d = d.assign(modèle=d["model_name"].map(MODEL_LABELS))
    col.plotly_chart(px.bar(d, x="scope_value", y="wape", color="modèle", barmode="group", title=title,
                            hover_data=["n", "bias_pct"], color_discrete_sequence=[BLUE, GREY],
                            labels={"scope_value": "", "wape": "WAPE (%)"})
                     .update_layout(height=320, margin=dict(t=40)), use_container_width=True)
st.caption("Attention : peu de jours fériés dans les fenêtres de test → l'erreur « férié » repose sur un petit "
           "nombre de jours (voir n au survol).")
m = safe("backtest_metrics", None, "month")
m = m[m["model_name"] == best["model_name"]]
st.plotly_chart(px.bar(m, x="scope_value", y="bias_pct", labels={"scope_value": "mois", "bias_pct": "biais (%)"},
                       title="Biais par mois du meilleur modèle (prévu − réel)", color_discrete_sequence=[BLUE])
                .update_layout(height=260, margin=dict(t=40)), use_container_width=True)

st.subheader("Performance par site")
s = safe("backtest_metrics", None, "site")
if len(s):
    piv = s.pivot(index="scope_value", columns="model_name", values="wape")
    if best["model_name"] in piv and base["model_name"] in piv:
        gain = (piv[base["model_name"]] - piv[best["model_name"]]).dropna()
        st.metric("Sites où le modèle bat la meilleure référence", f"{int((gain > 0).sum())} / {len(gain)}")
        names = safe("sites").set_index("site_id")["name"]
        tab = pd.DataFrame({"site": gain.index.map(lambda x: names.get(x, x)),
                            "WAPE modèle": piv[best["model_name"]].reindex(gain.index).round(1),
                            "WAPE référence": piv[base["model_name"]].reindex(gain.index).round(1),
                            "gain (pt)": gain.round(1)}).sort_values("gain (pt)")
        st.dataframe(tab, hide_index=True, use_container_width=True, height=300)

st.subheader("Importance des variables (permutation, dernier pli)")
imp = safe("feature_importance")
if len(imp):
    imp = imp.sort_values("importance").tail(15)
    st.plotly_chart(px.bar(imp, x="importance", y="feature", error_x="importance_std", orientation="h",
                           color_discrete_sequence=[BLUE], labels={"importance": "hausse de l'erreur absolue "
                                                                   "(normalisée) quand la variable est permutée"})
                    .update_layout(height=420, margin=dict(t=10)), use_container_width=True)

st.subheader("Analyse des erreurs")
p = safe("backtest_predictions", best["model_name"])
if len(p):
    p["erreur relative (%)"] = (p["y_pred"] - p["y_true"]) / p["y_true"].clip(lower=1) * 100
    c1, c2 = st.columns(2)
    c1.plotly_chart(px.histogram(p, x="erreur relative (%)", nbins=80, range_x=[-100, 100],
                                 color_discrete_sequence=[BLUE]).update_layout(height=300, margin=dict(t=10)),
                    use_container_width=True)
    c2.plotly_chart(px.scatter(p.sample(min(4000, len(p)), random_state=0), x="y_true", y="y_pred", opacity=0.3,
                               labels={"y_true": "réel", "y_pred": "prévu"}, color_discrete_sequence=[BLUE])
                    .add_shape(type="line", x0=0, y0=0, x1=p["y_true"].max(), y1=p["y_true"].max(),
                               line=dict(dash="dash", color=GREY)).update_layout(height=300, margin=dict(t=10)),
                    use_container_width=True)
if len(prod):
    acc = prod["tercile_accuracy"].iloc[0]
    if acc:
        st.caption(f"Classification secondaire (faible / moyenne / élevée, terciles par site) dérivée de la "
                   f"régression : exactitude {float(acc) * 100:.1f} % en backtest (hasard ≈ 33 %).")
