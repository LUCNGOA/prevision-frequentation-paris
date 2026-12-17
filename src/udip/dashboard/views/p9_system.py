import pandas as pd
import plotly.express as px
import requests
import streamlit as st

from udip import db
from udip.config import get_settings
from udip.dashboard.common import icon, safe

st.title("Système & monitoring")
s = get_settings()

st.subheader("Infrastructure — état des services")
h = pd.DataFrame(safe("service_health", default=[]))
if len(h):
    st.dataframe(h.assign(status=h["status"].map(icon)), hide_index=True, use_container_width=True)


def prom(query: str) -> pd.DataFrame:
    r = requests.get(f"{s.prometheus_url}/api/v1/query", params={"query": query}, timeout=3)
    r.raise_for_status()
    res = r.json()["data"]["result"]
    return pd.DataFrame([{**x["metric"], "value": float(x["value"][1])} for x in res])


st.subheader("Infrastructure — mémoire et CPU des processus applicatifs")
try:
    mem = prom("process_resident_memory_bytes")
    cpu = prom("rate(process_cpu_seconds_total[5m])")
    if len(mem):
        mem["Mo"] = (mem["value"] / 1e6).round(0)
        c1, c2 = st.columns(2)
        c1.plotly_chart(px.bar(mem, x="job", y="Mo", title="Mémoire résidente (Mo)").update_layout(height=280),
                        use_container_width=True)
        if len(cpu):
            cpu["% CPU"] = (cpu["value"] * 100).round(1)
            c2.plotly_chart(px.bar(cpu, x="job", y="% CPU", title="CPU (moyenne 5 min)").update_layout(height=280),
                            use_container_width=True)
    st.caption("Source : Prometheus (profil `observability`). Tableaux de bord détaillés : Grafana http://localhost:3000")
except Exception as exc:
    import psutil
    p = psutil.Process()
    st.info(f"Prometheus non démarré ({type(exc).__name__}) — profil `observability`. Mesure locale du processus "
            f"dashboard : {p.memory_info().rss / 1e6:.0f} Mo RSS.")

st.subheader("Erreurs et alertes récentes")
al = safe("alerts", 30)
if len(al):
    st.dataframe(al, hide_index=True, use_container_width=True, height=220)
else:
    st.success("Aucune alerte.")

st.subheader("Fraîcheur des données")
fr = db.read_df("""SELECT source_id, name, last_success_at, round(extract(epoch FROM now()-last_success_at)/3600) h
                   FROM meta.v_source_status WHERE n_batches > 0 ORDER BY h DESC""")
lag = db.scalar("SELECT current_date - max(day) FROM ops.daily_footfall")
st.metric("Jours depuis la dernière mesure de fréquentation", lag if lag is not None else "—",
          help="La Ville de Paris publie les comptages avec 2 à 4 jours de retard.")
st.dataframe(fr.rename(columns={"h": "heures depuis le dernier succès"}), hide_index=True, use_container_width=True)

mon = safe("monitoring", 200)
c1, c2 = st.columns(2)
with c1:
    st.subheader("Dérive des données (PSI)")
    st.caption("Distribution récente (28 j) vs historique : un écart n'implique pas forcément une perte de "
               "performance (ex. changement de saison).")
    d = mon[mon["kind"] == "data_drift"] if len(mon) else mon
    if len(d):
        last = d.sort_values("checked_at").groupby("subject").tail(1)
        st.dataframe(last.assign(status=last["status"].map(icon))[["subject", "value", "threshold", "status",
                                                                   "checked_at"]].round(3),
                     hide_index=True, use_container_width=True)
with c2:
    st.subheader("Dégradation du modèle")
    st.caption("Erreur réalisée des prévisions de production, une fois le réel connu, comparée à l'erreur de "
               f"backtest (alerte si > {s.perf_alert_ratio}×).")
    p = mon[mon["kind"] == "performance"] if len(mon) else mon
    if len(p):
        lastp = p.sort_values("checked_at").iloc[-1]
        st.metric("WAPE réalisé (28 j)", "—" if pd.isna(lastp["value"]) else f"{lastp['value']:.1f} %",
                  help=str(lastp["details"]))
        st.write(icon(lastp["status"]), "—", lastp["details"])
        hist = p.dropna(subset=["value"])
        if len(hist) > 1:
            st.plotly_chart(px.line(hist, x="checked_at", y="value", labels={"value": "WAPE réalisé (%)"})
                            .update_layout(height=220, margin=dict(t=10)), use_container_width=True)
