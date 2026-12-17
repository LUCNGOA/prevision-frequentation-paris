"""Suivi du modèle — deux notions distinctes, jamais confondues :

* **dérive des données** (data drift) : la distribution des entrées récentes s'écarte de celle de
  l'entraînement (PSI). Elle peut exister sans perte de performance, et inversement ;
* **dégradation des performances** : l'erreur réalisée des prévisions de production (une fois le réel
  connu) dépasse `perf_alert_ratio` × l'erreur de backtest.
"""
from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import text

from udip import db
from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger(__name__)
DRIFT_FEATURES = ["y_norm", "temperature_mean", "precipitation_sum", "n_events_1km"]


def psi(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    """Population Stability Index sur les quantiles de la référence (0 = identique ; > 0,25 = dérive forte)."""
    reference, current = reference[~np.isnan(reference)], current[~np.isnan(current)]
    if len(reference) < 50 or len(current) < 20:
        return float("nan")
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:
        return 0.0
    edges[0], edges[-1] = -np.inf, np.inf
    r = np.histogram(reference, edges)[0] / len(reference)
    c = np.histogram(current, edges)[0] / len(current)
    r, c = np.clip(r, 1e-4, None), np.clip(c, 1e-4, None)
    return float(np.sum((c - r) * np.log(c / r)))


def data_drift(window_days: int = 28) -> list[dict[str, Any]]:
    s = get_settings()
    df = db.read_df("""SELECT f.site_id, f.day, f.y, f.temperature_mean, f.precipitation_sum, f.n_events_1km
                       FROM analytics.site_day_features f WHERE f.y IS NOT NULL""")
    if df.empty:
        return []
    df["day"] = pd.to_datetime(df["day"])
    df["y_norm"] = df["y"] / df.groupby("site_id")["y"].transform("mean")
    last = df["day"].max()
    cur = df[df["day"] > last - pd.Timedelta(days=window_days)]
    ref = df[(df["day"] <= last - pd.Timedelta(days=window_days)) & (df["day"] > last - pd.Timedelta(days=400))]
    out = []
    for f in DRIFT_FEATURES:
        v = psi(ref[f].to_numpy(float), cur[f].to_numpy(float))
        status = "insufficient_data" if np.isnan(v) else ("alert" if v > s.drift_psi_threshold else
                                                           "warning" if v > 0.1 else "ok")
        out.append({"kind": "data_drift", "subject": f, "value": None if np.isnan(v) else v,
                    "threshold": s.drift_psi_threshold, "status": status,
                    "details": {"reference": f"{ref['day'].min().date() if len(ref) else None}.."
                                             f"{ref['day'].max().date() if len(ref) else None}",
                                "current_days": window_days,
                                "note": "saisonnalité : une dérive de y_norm ou de la température est attendue "
                                        "entre saisons ; à lire avec la performance réalisée"}})
    return out


def performance(window_days: int = 28) -> dict[str, Any]:
    s = get_settings()
    prod = db.read_df("SELECT model_version, backtest_wape FROM ml.model_versions WHERE status='production'")
    if prod.empty:
        return {"kind": "performance", "subject": "production_wape", "value": None, "threshold": None,
                "status": "insufficient_data", "details": {"reason": "aucun modèle en production"}}
    v, bw = prod.iloc[0]
    # erreur réalisée à l'horizon le plus long disponible pour chaque jour cible (comparable au backtest J+7)
    e = db.read_df("""SELECT DISTINCT ON (site_id, target_day) target_day, abs_error, actual
                      FROM ml.v_realized_errors WHERE model_version=:v
                      AND target_day > (SELECT max(day) FROM ops.daily_footfall) - :w
                      ORDER BY site_id, target_day, horizon DESC""", {"v": v, "w": window_days})
    n_days = e["target_day"].nunique() if len(e) else 0
    thr = float(bw) * s.perf_alert_ratio
    if n_days < 7:
        return {"kind": "performance", "subject": "production_wape", "value": None, "threshold": thr,
                "status": "insufficient_data",
                "details": {"model_version": v, "days_with_actuals": int(n_days), "backtest_wape": float(bw)}}
    wape = float(e["abs_error"].sum() / e["actual"].sum() * 100)
    status = "alert" if wape > thr else ("warning" if wape > float(bw) * 1.2 else "ok")
    return {"kind": "performance", "subject": "production_wape", "value": wape, "threshold": thr, "status": status,
            "details": {"model_version": v, "days_with_actuals": int(n_days), "backtest_wape": float(bw)}}


def run_monitoring() -> list[dict[str, Any]]:
    results = data_drift() + [performance()]
    with db.get_engine().begin() as c:
        for r in results:
            c.execute(text("""INSERT INTO ml.monitoring(kind, subject, value, threshold, status, details)
                              VALUES (:k,:s,:v,:t,:st,CAST(:d AS jsonb))"""),
                      {"k": r["kind"], "s": r["subject"], "v": r["value"], "t": r["threshold"], "st": r["status"],
                       "d": json.dumps(r["details"], default=str)})
    perf = results[-1]
    if perf["status"] == "alert":
        db.raise_alert("critical", "model_monitoring",
                       f"Dégradation : WAPE réalisé {perf['value']:.1f} % > seuil {perf['threshold']:.1f} %",
                       perf["details"])
    log.info("monitoring %s", [(r["subject"], r["status"]) for r in results])
    return results
