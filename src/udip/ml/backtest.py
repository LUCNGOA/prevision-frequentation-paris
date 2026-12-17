"""Backtesting temporel à origine glissante.

Pour chaque pli k : test = [T_k, T_k + fold_days - 1] ; entraînement sur les cibles ≤ T_k - H
(le modèle utilisé pour prévoir T_k ne doit pas avoir vu de données postérieures à T_k - H).
Chaque jour de test d est prévu avec les variables connues en d - H (retards ≥ 7). Toutes les
méthodes sont évaluées sur exactement les mêmes cases site × jour (comme dans la v0).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from udip.config import get_settings
from udip.features import H
from udip.logging_utils import get_logger
from udip.ml.metrics import metrics, scoped_metrics
from udip.ml.models import CATALOG, ModelSpec, fit

log = get_logger(__name__)


@dataclass
class Fold:
    k: int
    train_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp


def make_folds(last_day: pd.Timestamp, n_folds: int, fold_days: int, horizon: int = H) -> list[Fold]:
    folds = []
    for k in range(n_folds):
        test_end = last_day - pd.Timedelta(days=fold_days * (n_folds - 1 - k))
        test_start = test_end - pd.Timedelta(days=fold_days - 1)
        folds.append(Fold(k, test_start - pd.Timedelta(days=horizon), test_start, test_end))
    return folds


@dataclass
class BacktestResult:
    predictions: pd.DataFrame  # day, site_id, fold, y_true, <model>... (cases communes)
    metrics: pd.DataFrame      # model_name, scope, scope_value, n, mae, rmse, wape, bias_pct
    folds: list[Fold]
    summary: pd.DataFrame      # model_name, wape, mae, rmse, bias_pct (global)


def run_backtest(long: pd.DataFrame, specs: list[ModelSpec] | None = None, n_folds: int | None = None,
                 fold_days: int | None = None) -> BacktestResult:
    s = get_settings()
    specs = specs or CATALOG
    n_folds, fold_days = n_folds or s.backtest_folds, fold_days or s.fold_days
    obs = long[long["y"].notna()]
    last_day = obs["day"].max()
    folds = make_folds(last_day, n_folds, fold_days)
    parts = []
    for f in folds:
        train = long[(long["day"] <= f.train_end) & long["y"].notna()]
        test = long[(long["day"] >= f.test_start) & (long["day"] <= f.test_end) & long["y"].notna()].copy()
        if train.empty or test.empty:
            continue
        test["fold"] = f.k
        for spec in specs:
            m = fit(spec, train)
            test[spec.name] = m.predict(test)
        log.info("backtest fold=%d train_end=%s test=%s..%s rows=%d", f.k, f.train_end.date(), f.test_start.date(),
                 f.test_end.date(), len(test))
        parts.append(test)
    pred = pd.concat(parts, ignore_index=True)
    names = [sp.name for sp in specs]
    common = pred[names].notna().all(axis=1)
    pred = pred[common].rename(columns={"y": "y_true"})
    rows, summ = [], []
    for n in names:
        sm = scoped_metrics(pred.assign(y_pred=pred[n]))
        sm.insert(0, "model_name", n)
        rows.append(sm)
        summ.append({"model_name": n, **metrics(pred["y_true"], pred[n])})
    summary = pd.DataFrame(summ).sort_values("wape").reset_index(drop=True)
    log.info("backtest summary\n%s", summary.round(2).to_string())
    return BacktestResult(pred, pd.concat(rows, ignore_index=True), folds, summary)


def interval_quantiles(pred: pd.DataFrame, model: str, q: tuple[float, float] = (0.1, 0.9)) -> dict[str, tuple[float, float]]:
    """Quantiles empiriques du rapport réel/prévu par type de jour → intervalle à 80 % autour de la prévision."""
    from udip.ml.metrics import day_type
    r = (pred["y_true"] / pred[model].replace(0, np.nan)).replace([np.inf, -np.inf], np.nan)
    out = {}
    for t, g in r.groupby(day_type(pred)):
        g = g.dropna()
        if len(g) >= 30:
            out[str(t)] = (float(g.quantile(q[0])), float(g.quantile(q[1])))
    g = r.dropna()
    out["all"] = (float(g.quantile(q[0])), float(g.quantile(q[1])))
    return out
