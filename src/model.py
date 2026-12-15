"""Modèle de prévision à 7 jours (un seul modèle pour tous les sites) comparé aux prévisions simples."""
import pandas as pd, numpy as np, holidays, warnings, matplotlib
matplotlib.use("Agg"); warnings.filterwarnings("ignore")
import matplotlib.pyplot as plt
from sklearn.ensemble import HistGradientBoostingRegressor

P = pd.read_csv("data/sites_pivot.csv", index_col=0, parse_dates=True)
LAST = P.index.max()                                   # dernier jour observé
FUT = pd.date_range(P.index.min(), LAST + pd.Timedelta(days=7))   # on prolonge d'une semaine pour prévoir
P = P.reindex(FUT)
fr = holidays.France(years=[2025, 2026, 2027])
valid_days = P.dropna(how="all").index
TEST_START = valid_days.max() - pd.Timedelta(days=62)
TEST_START = pd.Timestamp(TEST_START.date())
H = 7                                                   # horizon : on prévoit t avec les données jusqu'à t-7

def features(S, level, cal=True):
    """S = passages / niveau moyen du site. Toutes les variables n'utilisent que des jours <= t-7."""
    F = {f"lag{k}": S.shift(k) for k in (7, 14, 21, 28)}
    F["moy7"] = S.shift(H).rolling(7, min_periods=4).mean()
    F["moy28"] = S.shift(H).rolling(28, min_periods=14).mean()
    n_d, n_s = len(S.index), len(S.columns)
    X = pd.DataFrame({k: v.values.ravel() for k, v in F.items()})
    X["date"] = np.repeat(S.index.values, n_s); X["site"] = np.tile(S.columns.values, n_d)
    X["niveau"] = X["site"].map(level).values
    d = pd.DatetimeIndex(X["date"])
    if cal:
        X["jour_semaine"] = d.dayofweek; X["ferie"] = [x in fr for x in d]; X["veille_ferie"] = [(x + pd.Timedelta(days=1)) in fr for x in d]
        X["lendemain_ferie"] = [(x - pd.Timedelta(days=1)) in fr for x in d]
        doy = d.dayofyear.values; X["saison_sin"] = np.sin(2*np.pi*doy/365.25); X["saison_cos"] = np.cos(2*np.pi*doy/365.25)
    return X

def fit_predict(train_end, cal=True):
    train_mask_days = P.index <= train_end
    level = P.loc[train_mask_days].mean()
    S = P / level
    X = features(S, level, cal); y = S.values.ravel()
    cols = [c for c in X.columns if c not in ("date", "site")]
    tr = (pd.DatetimeIndex(X["date"]) <= train_end) & ~np.isnan(y) & (X[["lag7", "moy28"]].notna().any(axis=1).values)
    m = HistGradientBoostingRegressor(loss="absolute_error", max_iter=250, learning_rate=0.05, max_depth=4, min_samples_leaf=40, l2_regularization=1.0, random_state=0)
    m.fit(X.loc[tr, cols], y[tr])
    pred = pd.DataFrame((m.predict(X[cols]).reshape(len(P.index), len(P.columns))), index=P.index, columns=P.columns) * level
    return pred, m, cols

# ---------- évaluation (mêmes 60 derniers jours et mêmes cases que les prévisions simples)
train_end = TEST_START - pd.Timedelta(days=1)
test = [d for d in valid_days if d >= TEST_START]
pred, model, cols = fit_predict(train_end, cal=True)
pred_nocal, _, _ = fit_predict(train_end, cal=False)
def nm(frames): return pd.DataFrame(np.nanmean(np.stack([f.values for f in frames]), axis=0), index=P.index, columns=P.columns)
base = {"Même jour la semaine dernière": P.shift(7), "Moyenne des 4 mêmes jours précédents": nm([P.shift(7*k) for k in range(1, 5)]), "Moyenne des 28 derniers jours": nm([P.shift(k) for k in range(7, 35)])}
allf = {**base, "Modèle sans calendrier": pred_nocal, "Modèle complet": pred}
common = P.loc[test].notna()
for f in allf.values(): common &= f.loc[test].notna()
A = P.loc[test].where(common); res = {}
for n, f in allf.items():
    e = (A - f.loc[test].where(common)).abs(); res[n] = dict(WAPE=e.sum().sum() / A.sum().sum() * 100, MAE=np.nanmean(e.values))
R = pd.DataFrame(res).T.sort_values("WAPE"); print(R.round(1).to_string()); R.to_csv("outputs/resultats_modeles.csv")
typ = pd.Series(np.where([d in fr for d in test], "férié", np.where(pd.DatetimeIndex(test).dayofweek >= 5, "week-end", "semaine")), index=test)
for n in ["Moyenne des 4 mêmes jours précédents", "Modèle complet"]:
    e = (A - allf[n].loc[test].where(common)).abs().sum(axis=1) / A.sum(axis=1) * 100
    print(n, e.groupby(typ).mean().round(1).to_dict())
# gain par site
es = lambda f: (A - f.loc[test].where(common)).abs().sum() / A.sum() * 100
gs = (es(base["Moyenne des 4 mêmes jours précédents"]) - es(pred)); print("sites où le modèle fait mieux que la référence:", int((gs > 0).sum()), "/", len(gs))
# importance par permutation (sur le jeu de test)
from sklearn.inspection import permutation_importance
S = P / P.loc[P.index <= train_end].mean(); lev = P.loc[P.index <= train_end].mean(); X = features(S, lev, True); y = S.values.ravel()
te = np.isin(X["date"].values, np.array(test, dtype="datetime64[ns]")) & ~np.isnan(y)
imp = permutation_importance(model, X.loc[te, cols], y[te], n_repeats=5, random_state=0, scoring="neg_mean_absolute_error")
IMP = pd.Series(imp.importances_mean, index=cols).sort_values(ascending=False); print((IMP / IMP.sum() * 100).round(0).head(6).to_string()); IMP.to_csv("outputs/importance_variables.csv")

# ---------- prévision de la semaine suivante (modèle réentraîné sur tout l'historique)
final, _, _ = fit_predict(LAST, cal=True)
nxt = pd.date_range(LAST + pd.Timedelta(days=1), LAST + pd.Timedelta(days=7))
final.loc[nxt].round(0).to_csv("outputs/prevision_semaine_suivante_par_site.csv")
print("prévision totale prochaine semaine:", final.loc[nxt].sum(axis=1).round(-2).astype(int).to_dict())
pred.to_csv("data/pred_test.csv"); final.to_csv("data/pred_final.csv")

# ---------- graphiques
BLUE, GRAY, INK, SOFT, GRID = "#257de0", "#9c9c9c", "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({"font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": SOFT, "xtick.color": SOFT, "ytick.color": SOFT, "axes.spines.top": False, "axes.spines.right": False, "text.color": INK})
fig, ax = plt.subplots(figsize=(9, 4.4)); order = R.index[::-1]; y = np.arange(len(order))
ax.barh(y, [R.loc[n, "WAPE"] for n in order], color=[BLUE if n == "Modèle complet" else "#c4c8cf" for n in order], height=0.55)
ax.set_yticks(y); ax.set_yticklabels(order, color=INK)
for yy, n in zip(y, order): ax.text(R.loc[n, "WAPE"] + 0.3, yy, f"{R.loc[n, 'WAPE']:.1f} %".replace(".", ","), va="center", fontsize=10.5)
ax.set_xlim(0, R["WAPE"].max() * 1.2); ax.set_xlabel("Erreur moyenne (WAPE, en % des passages réels) — plus bas = mieux"); ax.xaxis.grid(True, color=GRID); ax.set_axisbelow(True)
ax.set_title("Le modèle fait mieux que toutes les prévisions simples", loc="left", fontsize=12.5, pad=12); fig.tight_layout(); fig.savefig("outputs/04_modele_vs_references.png", dpi=170); plt.close(fig)

hist = pd.date_range(LAST - pd.Timedelta(days=62), LAST); hist = [d for d in hist if d in valid_days]
fig, ax = plt.subplots(figsize=(9.6, 4.6))
a = P.loc[hist].sum(axis=1) / 1000; ax.plot(a.index, a, color="#6b7280", lw=1.6, label="Réel")
pp = pred.loc[hist].where(P.loc[hist].notna()).sum(axis=1)[a.index] / 1000; ax.plot(pp.index, pp, color=BLUE, lw=2, label="Modèle (prévu 7 jours avant)")
fn = final.loc[nxt].sum(axis=1) / 1000; ax.plot(fn.index, fn, color=BLUE, lw=2, ls=(0, (3, 2)), marker="o", ms=4, label="Prévision des 7 prochains jours")
ax.axvspan(nxt[0] - pd.Timedelta(hours=12), nxt[-1] + pd.Timedelta(hours=12), color="#eef4fc", zorder=0)
ax.set_ylabel("Passages par jour (milliers, 79 sites)"); ax.yaxis.grid(True, color=GRID); ax.set_axisbelow(True); ax.legend(frameon=False, loc="lower left", fontsize=10)
ax.set_title("Prévu contre réel sur 60 jours, puis prévision de la semaine du 14 au 20 décembre", loc="left", fontsize=12.5, pad=12)
fig.autofmt_xdate(); fig.tight_layout(); fig.savefig("outputs/05_prevu_vs_reel.png", dpi=170); plt.close(fig)
