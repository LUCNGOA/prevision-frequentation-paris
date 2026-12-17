"""Dashboard Streamlit — point d'entrée multipage. Toutes les vues lisent les vraies données
(PostgreSQL, MinIO, MLflow, Prefect, Prometheus) ; aucune métrique n'est codée en dur."""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # src/ (exécution via `streamlit run`)

from udip.dashboard import common

st.set_page_config(page_title="Urban Data Intelligence Platform", page_icon="🏙️", layout="wide")
common.style()

V = "views"
pages = {
    "Vue d'ensemble": [st.Page(f"{V}/p1_overview.py", title="Executive overview", icon="🏠", default=True)],
    "Données": [
        st.Page(f"{V}/p2_sources.py", title="Sources de données", icon="🗂️"),
        st.Page(f"{V}/p3_engineering.py", title="Data engineering", icon="🛠️"),
        st.Page(f"{V}/p4_eda.py", title="Analyse exploratoire", icon="🔎"),
    ],
    "Modèles": [
        st.Page(f"{V}/p5_ml.py", title="Machine learning", icon="🤖"),
        st.Page(f"{V}/p6_forecast.py", title="Prévisions", icon="📈"),
        st.Page(f"{V}/p7_mlops.py", title="MLOps", icon="🧪"),
    ],
    "Exploitation": [
        st.Page(f"{V}/p8_pipelines.py", title="Pipelines", icon="⏱️"),
        st.Page(f"{V}/p9_system.py", title="Système & monitoring", icon="🩺"),
    ],
}
common.synthetic_banner()
st.navigation(pages).run()
