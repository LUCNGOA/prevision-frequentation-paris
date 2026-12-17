"""Fonctions communes : variables du modèle et entraînement (horizon 7 jours)."""
import pandas as pd, numpy as np, holidays
from sklearn.ensemble import HistGradientBoostingRegressor
H = 7
FR = holidays.France(years=[2025, 2026, 2027])

def features(S, level, cal=True):
    F = {f"lag{k}": S.shift(k) for k in (7, 14, 21, 28)}
    F["moy7"] = S.shift(H).rolling(7, min_periods=4).mean()
    F["moy28"] = S.shift(H).rolling(28, min_periods=14).mean()
    n_d, n_s = len(S.index), len(S.columns)
    X = pd.DataFrame({k: v.values.ravel() for k, v in F.items()})
    X["date"] = np.repeat(S.index.values, n_s); X["site"] = np.tile(S.columns.values, n_d); X["niveau"] = X["site"].map(level).values
    d = pd.DatetimeIndex(X["date"])
    if cal:
        X["jour_semaine"] = d.dayofweek; X["ferie"] = [x in FR for x in d]; X["veille_ferie"] = [(x + pd.Timedelta(days=1)) in FR for x in d]
        X["lendemain_ferie"] = [(x - pd.Timedelta(days=1)) in FR for x in d]
        doy = d.dayofyear.values; X["saison_sin"] = np.sin(2*np.pi*doy/365.25); X["saison_cos"] = np.cos(2*np.pi*doy/365.25)
    return X

def fit_predict(P, train_end, cal=True):
    level = P.loc[P.index <= train_end].mean(); S = P / level
    X = features(S, level, cal); y = S.values.ravel(); cols = [c for c in X.columns if c not in ("date", "site")]
    tr = (pd.DatetimeIndex(X["date"]) <= train_end) & ~np.isnan(y) & (X[["lag7", "moy28"]].notna().any(axis=1).values)
    m = HistGradientBoostingRegressor(loss="absolute_error", max_iter=250, learning_rate=0.05, max_depth=4, min_samples_leaf=40, l2_regularization=1.0, random_state=0)
    m.fit(X.loc[tr, cols], y[tr])
    return pd.DataFrame(m.predict(X[cols]).reshape(len(P.index), len(P.columns)), index=P.index, columns=P.columns) * level
