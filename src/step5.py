"""Étape 5 : regroupement des sites, analyse des biais, suivi de la dérive."""
import pandas as pd, numpy as np, warnings, matplotlib
matplotlib.use("Agg"); warnings.filterwarnings("ignore")
import matplotlib.pyplot as plt
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from forecast_lib import fit_predict, FR

BLUE, ORANGE, AQUA, GRAY, INK, SOFT, GRID = "#257de0", "#f47230", "#00b894", "#9c9c9c", "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({"font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": SOFT, "xtick.color": SOFT, "ytick.color": SOFT, "axes.spines.top": False, "axes.spines.right": False, "text.color": INK})
P = pd.read_csv("data/sites_pivot.csv", index_col=0, parse_dates=True)
names = pd.read_csv("data/sites_quotidiens.csv").drop_duplicates("site").set_index("site")["nom"]; names.index = names.index.astype(str)
P.columns = P.columns.astype(str)
LAST = P.index.max(); P = P.reindex(pd.date_range(P.index.min(), LAST + pd.Timedelta(days=7)))
valid = P.dropna(how="all").index
JOURS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]

# ================= 1) REGROUPEMENT DES SITES (profil de la semaine) =================
nf = P.loc[[d for d in valid if d not in FR]]
prof = nf.groupby(nf.index.dayofweek).mean().T          # site x 7 jours
prof = prof.div(prof.mean(axis=1), axis=0)              # chaque site : moyenne de la semaine = 1
sil = {k: silhouette_score(prof, KMeans(k, n_init=20, random_state=0).fit_predict(prof)) for k in range(2, 7)}
print("silhouette par k:", {k: round(v, 2) for k, v in sil.items()})
K = 3
km = KMeans(K, n_init=50, random_state=0).fit(prof); lab = pd.Series(km.labels_, index=prof.index)
cent = pd.DataFrame(km.cluster_centers_, columns=JOURS)
we = cent[["sam", "dim"]].mean(axis=1) / cent[["lun", "mar", "mer", "jeu", "ven"]].mean(axis=1)
order = we.sort_values().index.tolist()                  # du plus "semaine" au plus "week-end"
label = {order[0]: "Navetteurs (semaine)", order[1]: "Mixtes", order[2]: "Loisirs (week-end)"}
col = {order[0]: BLUE, order[1]: ORANGE, order[2]: AQUA}
for c in order:
    ex = names.reindex(lab[lab == c].index).dropna().head(3).tolist()
    print(f"{label[c]}: {int((lab == c).sum())} sites ; ratio week-end/semaine = {we[c]:.2f} ; exemples: {ex}")
lab.map(label).rename("groupe").to_frame().assign(nom=names.reindex(lab.index)).to_csv("outputs/groupes_sites.csv")
fig, ax = plt.subplots(figsize=(8.8, 4.6))
for c in order:
    ax.plot(JOURS, cent.loc[c], color=col[c], lw=2.4, marker="o", ms=5)
    ax.text(6.12, cent.loc[c, "dim"], f"{label[c]}\n{int((lab == c).sum())} sites", color=INK, fontsize=10, va="center")
ax.axhline(1, color=GRAY, lw=1, ls=(0, (4, 3))); ax.set_xlim(-0.2, 7.6); ax.set_ylabel("Indice (1 = moyenne du site)"); ax.yaxis.grid(True, color=GRID); ax.set_axisbelow(True)
ax.set_title("Trois façons d'utiliser la ville : le trafic de semaine, mixte, et celui du week-end", loc="left", fontsize=12.5, pad=12)
fig.tight_layout(); fig.savefig("outputs/06_groupes_de_sites.png", dpi=170); plt.close(fig)

# ================= 2) PRÉVISIONS GLISSANTES (réentraînement chaque mois) =================
months = pd.date_range("2026-03-01", valid.max(), freq="MS")
pred = pd.DataFrame(np.nan, index=P.index, columns=P.columns)
for m in months:
    end = m + pd.offsets.MonthEnd(0); pm = fit_predict(P, m - pd.Timedelta(days=1)); idx = (P.index >= m) & (P.index <= end); pred.loc[idx] = pm.loc[idx]
ok = P.notna() & pred.notna(); A, Pr = P.where(ok), pred.where(ok)
dayrange = A.dropna(how="all").index
err_day = ((A - Pr).abs().sum(axis=1) / A.sum(axis=1) * 100).loc[dayrange]
print("WAPE glissant global (mars -> déc):", round(((A - Pr).abs().sum().sum() / A.sum().sum()) * 100, 1), "%")

# ================= 3) ANALYSE DES BIAIS =================
E = (Pr - A); rel_bias = E.sum().sum() / A.sum().sum() * 100
print("biais global (prévu - réel) :", round(rel_bias, 1), "%")
dow = pd.Series(dayrange.dayofweek, index=dayrange)
print("WAPE par jour:", {JOURS[d]: round(((A - Pr).abs().loc[dow[dow == d].index].sum().sum() / A.loc[dow[dow == d].index].sum().sum()) * 100, 1) for d in range(7)})
print("biais par mois (prévu - réel, %):", {str(k): round(v, 1) for k, v in (E.sum(axis=1).groupby(E.index.to_period("M")).sum() / A.sum(axis=1).groupby(A.index.to_period("M")).sum() * 100).dropna().items()})
lvl = A.mean(); terc = pd.qcut(lvl, 3, labels=["petits sites", "sites moyens", "gros sites"])
print("WAPE par taille de site:", {t: round(((A - Pr).abs()[terc[terc == t].index].sum().sum() / A[terc[terc == t].index].sum().sum()) * 100, 1) for t in terc.cat.categories})
print("WAPE par groupe:", {label[c]: round(((A - Pr).abs()[lab[lab == c].index.intersection(A.columns)].sum().sum() / A[lab[lab == c].index.intersection(A.columns)].sum().sum()) * 100, 1) for c in order})
fer = pd.Series([d in FR for d in dayrange], index=dayrange)
print("WAPE jours fériés / autres:", round(err_day[fer].mean(), 1), "/", round(err_day[~fer].mean(), 1), "; nb fériés:", int(fer.sum()))

# ================= 4) SUIVI DE LA DÉRIVE =================
roll = err_day.rolling(14, min_periods=10).mean()
ref = err_day.loc[:"2026-04-30"].median(); seuil = ref * 1.5
alert = roll > seuil
print(f"référence (mars-avril, médiane de l'erreur quotidienne) = {ref:.1f} % ; seuil d'alerte = {seuil:.1f} %")
print("jours en alerte:", int(alert.sum()), "; périodes:", [(str(a.date()), str(b.date())) for a, b in zip(roll.index[alert & ~alert.shift(1, fill_value=False)], roll.index[alert & ~alert.shift(-1, fill_value=False)])])
err_day.rename("erreur_quotidienne_pct").to_frame().assign(erreur_14j=roll, seuil=seuil, alerte=alert).to_csv("outputs/suivi_derive.csv")
fig, ax = plt.subplots(figsize=(9.6, 4.6))
ax.plot(err_day.index, err_day, color="#cfd8e3", lw=1, label="Erreur du jour")
ax.plot(roll.index, roll, color=BLUE, lw=2.2, label="Erreur moyenne sur 14 jours")
ax.axhline(seuil, color=ORANGE, lw=1.6, ls=(0, (5, 3))); ax.text(err_day.index[3], seuil + 1.2, f"seuil d'alerte ({seuil:.0f} %)".replace(".", ","), color=INK, fontsize=10)
if alert.any():
    for a, b in zip(roll.index[alert & ~alert.shift(1, fill_value=False)], roll.index[alert & ~alert.shift(-1, fill_value=False)]): ax.axvspan(a, b, color="#fdeadd", zorder=0)
ax.set_ylabel("Erreur (WAPE, %)"); ax.yaxis.grid(True, color=GRID); ax.set_axisbelow(True); ax.legend(frameon=False, loc="upper left", ncols=2, fontsize=10)
ax.set_title("Suivi de la dérive : l'alerte se déclenche quand l'erreur dépasse 1,5 fois la normale", loc="left", fontsize=12.5, pad=12)
fig.autofmt_xdate(); fig.tight_layout(); fig.savefig("outputs/07_suivi_derive.png", dpi=170); plt.close(fig)
