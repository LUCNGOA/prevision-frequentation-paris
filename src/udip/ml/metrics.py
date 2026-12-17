"""Métriques de prévision. WAPE = Σ|erreur| / Σ réel (les gros sites pèsent plus, lisible en %)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def metrics(y: np.ndarray | pd.Series, p: np.ndarray | pd.Series) -> dict[str, float]:
    y, p = np.asarray(y, float), np.asarray(p, float)
    m = ~(np.isnan(y) | np.isnan(p))
    y, p = y[m], p[m]
    if len(y) == 0 or y.sum() == 0:
        return {"n": int(len(y)), "mae": np.nan, "rmse": np.nan, "wape": np.nan, "bias_pct": np.nan}
    e = p - y
    return {"n": int(len(y)), "mae": float(np.mean(np.abs(e))), "rmse": float(np.sqrt(np.mean(e ** 2))),
            "wape": float(np.abs(e).sum() / y.sum() * 100), "bias_pct": float(e.sum() / y.sum() * 100)}


def day_type(df: pd.DataFrame) -> pd.Series:
    return pd.Series(np.where(df["is_holiday"].astype(bool), "férié",
                              np.where(df["is_weekend"].astype(bool), "week-end", "semaine")), index=df.index)


def scoped_metrics(pred: pd.DataFrame, model_col: str = "y_pred") -> pd.DataFrame:
    """Métriques globales, par pli, site, type de jour et mois. `pred` : day, site_id, fold, y_true, y_pred, …"""
    rows = []
    scopes = {"global": pd.Series("all", index=pred.index), "fold": pred["fold"].astype(str),
              "site": pred["site_id"].astype(str), "day_type": day_type(pred),
              "month": pd.to_datetime(pred["day"]).dt.strftime("%Y-%m")}
    for scope, key in scopes.items():
        for val, g in pred.groupby(key):
            rows.append({"scope": scope, "scope_value": str(val), **metrics(g["y_true"], g[model_col])})
    return pd.DataFrame(rows)


def tercile_accuracy(pred: pd.DataFrame, levels: pd.DataFrame) -> float:
    """Classification secondaire faible/moyenne/élevée : classe prédite (via la régression) vs classe réelle,
    seuils = terciles de chaque site sur la période d'entraînement."""
    m = pred.merge(levels, on="site_id")
    cls = lambda v: np.where(v <= m["q33"], 0, np.where(v <= m["q66"], 1, 2))
    return float((cls(m["y_true"]) == cls(m["y_pred"])).mean()) if len(m) else float("nan")
