import pandas as pd
import streamlit as st

from udip.dashboard.common import ago, empty_state, icon, safe

st.title("Sources de données")
st.caption("Six familles de sources indépendantes, chacune avec son connecteur, son historique d'ingestion et "
           "ses contrôles. Une source en échec est signalée sans bloquer les autres.")

src = safe("source_status")
if src.empty:
    empty_state("Registre des sources vide.")
    st.stop()
src["dernier succès"] = src["last_success_at"].map(ago)
src["état"] = src["last_status"].fillna("jamais ingérée").map(icon)
src["volume"] = (src["total_bytes"].fillna(0) / 1e6).round(1).astype(str) + " Mo"
show = src[["name", "provider", "format", "état", "dernier succès", "n_batches", "n_failed", "total_records",
            "volume", "is_synthetic"]].rename(columns={
                "name": "source", "provider": "fournisseur", "n_batches": "lots", "n_failed": "échecs",
                "total_records": "enregistrements reçus", "is_synthetic": "synthétique"})
st.dataframe(show, hide_index=True, use_container_width=True)

errors = src[src["last_status"] == "failed"]
if len(errors):
    st.subheader("Erreurs en cours")
    for r in errors.itertuples():
        st.error(f"**{r.name}** — {r.last_error}")

st.subheader("Fiches des sources")
for r in src.itertuples():
    with st.expander(f"{r.name} — {r.provider}"):
        st.markdown(f"""
- **URL** : `{r.url}`
- **Format** : {r.format} · **Granularité** : {r.granularity}
- **Fréquence de mise à jour** : {r.update_frequency} · **Historique** : {r.history_available}
- **Acquisition** : {r.acquisition_method}
- **Licence** : {r.license}
- **Limites** : {r.limitations}
""")

st.subheader("Historique d'ingestion (200 derniers lots)")
hist = safe("ingestion_history", 200)
if len(hist):
    hist["status"] = hist["status"].map(icon)
    hist["Mo"] = (hist["bytes"].fillna(0) / 1e6).round(2)
    st.dataframe(hist[["started_at", "source_id", "dataset", "status", "processing_status", "n_records", "n_loaded",
                       "Mo", "error", "processing_error"]], hide_index=True, use_container_width=True, height=360)
    st.caption("`no_new_data` : contenu identique au dernier lot (empreinte SHA-256) → rien n'est réécrit.")
_ = pd
