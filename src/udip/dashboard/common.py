"""Éléments partagés du dashboard : accès aux données mis en cache, style, formatage."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

import pandas as pd
import streamlit as st

from udip import repository

T = TypeVar("T")
BLUE, GREY, ORANGE, GREEN, RED = "#2563eb", "#9ca3af", "#f97316", "#16a34a", "#dc2626"
STATUS_ICON = {"pass": "🟢", "warn": "🟠", "fail": "🔴", "success": "🟢", "failed": "🔴", "running": "🔵",
               "skipped": "⚪", "no_new_data": "⚪", "up": "🟢", "down": "🔴", "degraded": "🟠",
               "not_started": "⚪", "not_configured": "⚪", "ok": "🟢", "warning": "🟠", "alert": "🔴",
               "insufficient_data": "⚪", "production": "🟢", "candidate": "🔵", "rejected": "🔴", "archived": "⚪"}
MODEL_LABELS = {"naive_lag7": "Naïf : même jour S-1", "seasonal_mean4": "Moyenne 4 mêmes jours",
                "mean28": "Moyenne 28 jours", "ridge": "Ridge", "random_forest": "Random Forest",
                "hgb": "HistGradientBoosting", "hgb_no_weather": "HGB sans météo",
                "hgb_no_calendar": "HGB sans calendrier"}


def style() -> None:
    st.markdown("""<style>
      .block-container {padding-top: 1.6rem;}
      div[data-testid="stMetricValue"] {font-size: 1.55rem;}
      .udip-note {color:#6b7280; font-size:0.85rem;}
    </style>""", unsafe_allow_html=True)


@st.cache_data(ttl=60, show_spinner=False)
def cached(name: str, *args: Any) -> Any:
    """Appelle repository.<name>(*args) avec un cache de 60 s (les données changent au plus quelques fois par jour)."""
    fn: Callable[..., Any] = getattr(repository, name)
    return fn(*args)


def safe(name: str, *args: Any, default: Any = None) -> Any:
    try:
        return cached(name, *args)
    except Exception as exc:
        st.error(f"Lecture impossible ({name}) : {exc}")
        return pd.DataFrame() if default is None else default


def synthetic_banner() -> None:
    try:
        ov = cached("overview")
    except Exception:
        return
    if ov.get("synthetic"):
        st.warning("⚠️ **Mode démonstration : données SYNTHÉTIQUES.** Les chiffres affichés ne sont pas des "
                   "mesures réelles (DATA_MODE=demo).")


def ago(ts: Any) -> str:
    if ts is None or (isinstance(ts, float) and pd.isna(ts)):
        return "jamais"
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize(UTC)
    s = (datetime.now(UTC) - t.to_pydatetime()).total_seconds()
    return f"il y a {int(s // 60)} min" if s < 3600 else (f"il y a {s / 3600:.1f} h" if s < 172800
                                                          else f"il y a {s / 86400:.0f} j")


def fmt_int(v: Any) -> str:
    return "—" if v is None or pd.isna(v) else f"{int(round(float(v))):,}".replace(",", " ")


def fmt_pct(v: Any, d: int = 1) -> str:
    return "—" if v is None or pd.isna(v) else f"{float(v):.{d}f} %".replace(".", ",")


def icon(status: Any) -> str:
    return f"{STATUS_ICON.get(str(status), '•')} {status}"


def empty_state(msg: str) -> None:
    st.info(f"{msg}\n\nLe pipeline n'a peut-être pas encore tourné : voir la page **Pipelines**.")
