"""Exploration + prévisions simples de référence (horizon 7 jours)."""
import pandas as pd, numpy as np, holidays, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from prepare import load_clean

BLUE, GRAY, INK, SOFT, GRID = "#257de0", "#9c9c9c", "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({"font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": SOFT, "xtick.color": SOFT, "ytick.color": SOFT,
                     "axes.spines.top": False, "axes.spines.right": False, "text.color": INK})
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]

g, st = load_clean()
P = g.pivot(index="date", columns="site", values="passages")
P = P.reindex(pd.date_range(P.index.min(), P.index.max()))
tot = P.sum(axis=1, min_count=1)
# jours de panne : total très en dessous du niveau local (médiane glissante) ou absent
med = tot.rolling(15, center=True, min_periods=5).median()
panne = tot.isna() | (tot < 0.3 * med)
print("jours de panne écartés:", [d.date().isoformat() for d in tot.index[panne]])
P.loc[panne] = np.nan; tot = P.sum(axis=1, min_count=1)
fr = holidays.France(years=[2025, 2026]); ferie = pd.Series([d in fr for d in P.index], index=P.index)
P.to_csv("data/sites_pivot.csv")

# --- 1. profil par jour de semaine (indice 100 = moyenne de la semaine), hors fériés
t = tot[~ferie & tot.notna()]
prof = t.groupby(t.index.dayofweek).mean(); prof = prof / prof.mean() * 100
fig, ax = plt.subplots(figsize=(8.6, 4.4))
bars = ax.bar(JOURS, prof.values, color=BLUE, width=0.62)
for b, v in zip(bars, prof.values): ax.text(b.get_x() + b.get_width()/2, v + 1.5, f"{v:.0f}", ha="center", color=INK, fontsize=10.5)
ax.axhline(100, color=GRAY, lw=1, ls=(0, (4, 3))); ax.text(6.45, 101.5, "moyenne = 100", ha="right", color=SOFT, fontsize=9.5)
ax.set_ylim(0, max(prof) * 1.18); ax.set_ylabel("Indice de passages (100 = moyenne)"); ax.yaxis.grid(True, color=GRID); ax.set_axisbelow(True)
ax.set_title("Le trafic est le plus fort en semaine, nettement plus faible le week-end", loc="left", fontsize=12.5, color=INK, pad=12)
fig.tight_layout(); fig.savefig("outputs/01_profil_jours_semaine.png", dpi=170); plt.close(fig)
print("profil:", dict(zip(JOURS, prof.round(0).astype(int))))

# --- 2. total quotidien + moyenne 7 jours
fig, ax = plt.subplots(figsize=(9.6, 4.6))
ax.plot(tot.index, tot / 1000, color="#cfd8e3", lw=1, label="Total quotidien")
ax.plot(tot.rolling(7, min_periods=5, center=True).mean().index, (tot.rolling(7, min_periods=5, center=True).mean()) / 1000, color=BLUE, lw=2, label="Moyenne sur 7 jours")
ax.set_ylabel("Passages par jour (milliers, 79 sites)"); ax.yaxis.grid(True, color=GRID); ax.set_axisbelow(True)
m7 = tot.rolling(7, min_periods=5, center=True).mean()
for d in [pd.Timestamp("2026-08-15"), pd.Timestamp("2025-12-27")]:
    if d in m7.index: ax.annotate({8: "creux d'août", 12: "creux de fin d'année"}[d.month], (d, m7[d]/1000), xytext=(0, -30), textcoords="offset points", ha="center", color=SOFT, fontsize=9.5, arrowprops=dict(arrowstyle="-", color=GRAY, lw=0.8))
ax.legend(frameon=False, loc="upper left", ncols=2, fontsize=10)
ax.set_title("Le trafic suit les saisons : pics en juin et à la rentrée, creux en août et fin d'année", loc="left", fontsize=12.5, pad=12)
fig.autofmt_xdate(); fig.tight_layout(); fig.savefig("outputs/02_total_quotidien.png", dpi=170); plt.close(fig)

# --- 3. prévisions simples de référence, horizon 7 jours, 8 dernières semaines valides
def lag(df, k): return df.shift(k)
def nanmean_of(frames):
    return pd.DataFrame(np.nanmean(np.stack([f.values for f in frames]), axis=0), index=P.index, columns=P.columns)
import warnings; warnings.filterwarnings("ignore")
F = {
 "Même jour la semaine dernière": lag(P, 7),
 "Moyenne des 4 mêmes jours précédents": nanmean_of([lag(P, 7*k) for k in range(1, 5)]),
 "Moyenne des 28 derniers jours": nanmean_of([lag(P, k) for k in range(7, 35)]),
}
test = pd.date_range(tot.dropna().index.max() - pd.Timedelta(days=62), tot.dropna().index.max())
test = [d for d in test if d in P.index and not np.isnan(tot[d])]
# on compare les trois méthodes sur exactement les mêmes cases (site, jour)
common = P.loc[test].notna()
for f in F.values(): common &= f.loc[test].notna()
res = {}
for name, f in F.items():
    a, p = P.loc[test].where(common), f.loc[test].where(common)
    err = (a - p).abs(); res[name] = dict(WAPE=err.sum().sum() / a.sum().sum() * 100, MAE=np.nanmean(err.values), n=int(common.sum().sum()))
R = pd.DataFrame(res).T.sort_values("WAPE"); print(R.round(1).to_string())
print("test:", test[0].date(), "->", test[-1].date(), len(test), "jours")
# erreur selon le type de jour pour la meilleure référence
best = R.index[0]; a, p = P.loc[test].where(common), F[best].loc[test].where(common); e = (a - p).abs().sum(axis=1) / a.sum(axis=1) * 100
typ = pd.Series(np.where([d in fr for d in test], "jour férié", np.where(pd.DatetimeIndex(test).dayofweek >= 5, "week-end", "semaine")), index=test)
print("erreur (WAPE %) de", best, "par type de jour:\n", e.groupby(typ).mean().round(1).to_string(), "\nnb jours:", typ.value_counts().to_dict())
fig, ax = plt.subplots(figsize=(8.6, 3.8))
y = np.arange(len(R))[::-1]; ax.barh(y, R["WAPE"], color=BLUE, height=0.5)
ax.set_yticks(y); ax.set_yticklabels(R.index, color=INK)
for yy, v in zip(y, R["WAPE"]): ax.text(v + 0.4, yy, f"{v:.1f} %".replace('.', ','), va="center", color=INK, fontsize=10.5)
ax.set_xlim(0, R["WAPE"].max() * 1.2); ax.set_xlabel("Erreur moyenne (WAPE, en % des passages réels) — plus bas = mieux"); ax.xaxis.grid(True, color=GRID); ax.set_axisbelow(True)
ax.set_title("Les trois prévisions simples de référence, horizon 7 jours", loc="left", fontsize=12.5, pad=12)
fig.tight_layout(); fig.savefig("outputs/03_previsions_reference.png", dpi=170); plt.close(fig)
R.to_csv("outputs/baselines.csv")
