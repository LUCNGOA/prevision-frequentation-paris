"""Catalogue de modèles comparés. Tous prévoient y(t) avec l'information disponible en t-7.

Les modèles appris travaillent sur des grandeurs normalisées par le niveau moyen du site
(calculé sur la seule fenêtre d'entraînement) : un modèle unique sert tous les sites.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from udip.features import SCALE_COLS, model_features


@dataclass
class ModelSpec:
    name: str
    kind: str  # baseline | ml
    algorithm: str
    params: dict[str, Any] = field(default_factory=dict)
    feature_opts: dict[str, bool] = field(default_factory=dict)
    baseline_col: str | None = None
    description: str = ""

    @property
    def features(self) -> list[str]:
        return model_features(**self.feature_opts) if self.kind == "ml" else []


HGB_PARAMS = {"loss": "absolute_error", "max_iter": 250, "learning_rate": 0.05, "max_depth": 4,
              "min_samples_leaf": 40, "l2_regularization": 1.0, "random_state": 0}

CATALOG: list[ModelSpec] = [
    ModelSpec("naive_lag7", "baseline", "naive", baseline_col="lag7",
              description="même jour la semaine précédente"),
    ModelSpec("seasonal_mean4", "baseline", "naive", baseline_col="same_dow_mean4",
              description="moyenne des 4 mêmes jours de semaine précédents"),
    ModelSpec("mean28", "baseline", "naive", baseline_col="mean28", description="moyenne des 28 jours (t-34..t-7)"),
    ModelSpec("ridge", "ml", "Ridge", {"alpha": 1.0}, description="régression linéaire régularisée"),
    ModelSpec("random_forest", "ml", "RandomForestRegressor",
              {"n_estimators": 150, "max_depth": 14, "min_samples_leaf": 20, "max_features": 0.5,
               "max_samples": 0.7, "n_jobs": 2, "random_state": 0}, description="forêt aléatoire"),
    ModelSpec("hgb", "ml", "HistGradientBoostingRegressor", HGB_PARAMS,
              description="gradient boosting (perte absolue) — toutes variables"),
    ModelSpec("hgb_no_weather", "ml", "HistGradientBoostingRegressor", HGB_PARAMS, {"use_weather": False},
              description="ablation : sans météo"),
    ModelSpec("hgb_no_calendar", "ml", "HistGradientBoostingRegressor", HGB_PARAMS,
              {"use_weather": False, "use_calendar": False, "use_geo": False},
              description="ablation : sans calendrier ni météo ni géo (≈ « modèle sans calendrier » v0)"),
]
BY_NAME = {m.name: m for m in CATALOG}


def site_levels(train: pd.DataFrame) -> pd.Series:
    return train.groupby("site_id")["y"].mean()


def normalise(df: pd.DataFrame, levels: pd.Series) -> pd.DataFrame:
    out = df.copy()
    lev = out["site_id"].map(levels)
    out["level"] = lev
    for c in SCALE_COLS + ["y"]:
        if c in out:
            out[c] = out[c] / lev
    return out


def build_estimator(spec: ModelSpec) -> Any:
    feats = spec.features
    if spec.algorithm == "HistGradientBoostingRegressor":
        return HistGradientBoostingRegressor(**spec.params)
    if spec.algorithm == "RandomForestRegressor":
        return Pipeline([("impute", SimpleImputer(strategy="median")), ("rf", RandomForestRegressor(**spec.params))])
    if spec.algorithm == "Ridge":
        num = [f for f in feats if f != "day_of_week"]
        pre = ColumnTransformer([
            ("num", Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]), num),
            ("dow", OneHotEncoder(handle_unknown="ignore"), ["day_of_week"]),
        ])
        return Pipeline([("pre", pre), ("ridge", Ridge(**spec.params))])
    raise ValueError(spec.algorithm)


@dataclass
class FittedModel:
    """Modèle appris + tout ce qu'il faut pour prévoir (artefact sérialisé)."""

    spec: ModelSpec
    estimator: Any
    levels: pd.Series
    features: list[str]
    train_start: str
    train_end: str
    n_train_rows: int
    interval_q: dict[str, tuple[float, float]] = field(default_factory=dict)

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        if self.spec.kind == "baseline":
            return df[self.spec.baseline_col].to_numpy(float)
        X = normalise(df, self.levels)
        X = X[self.features].astype(float)
        yhat = self.estimator.predict(X) * df["site_id"].map(self.levels).to_numpy(float)
        return np.clip(yhat, 0, None)


def fit(spec: ModelSpec, train: pd.DataFrame) -> FittedModel:
    """Entraîne sur les lignes avec cible connue et au moins un retard disponible."""
    levels = site_levels(train)
    if spec.kind == "baseline":
        return FittedModel(spec, None, levels, [], str(train["day"].min().date()), str(train["day"].max().date()), 0)
    d = normalise(train, levels)
    mask = d["y"].notna() & d[["lag7", "mean28"]].notna().any(axis=1) & d["level"].notna()
    X, y = d.loc[mask, spec.features].astype(float), d.loc[mask, "y"].to_numpy(float)
    est = build_estimator(spec)
    est.fit(X, y)
    return FittedModel(spec, est, levels, spec.features, str(train["day"].min().date()),
                       str(train["day"].max().date()), int(mask.sum()))
