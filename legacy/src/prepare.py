"""Nettoyage : regroupe les capteurs par site, écarte les compteurs en panne, produit une table site x jour."""
import pandas as pd, numpy as np

def load_clean(path="data/passages_quotidiens.csv", min_days=300, min_mean=50):
    d = pd.read_csv(path, parse_dates=["date"])
    d["site"] = d["id_compteur"].str.split("-").str[0]
    # un site peut avoir 2 capteurs (un par sens) : on somme les sens, et on garde le nombre de capteurs vus
    g = d.groupby(["site", "date"]).agg(nom=("nom", "first"), passages=("passages", "sum"), capteurs=("id_compteur", "nunique")).reset_index()
    nmax = g.groupby("site")["capteurs"].transform("max")
    g = g[g["capteurs"] == nmax]          # on retire les jours où un sens manque (sinon le total est faussé)
    st = g.groupby("site").agg(nom=("nom", "first"), jours=("date", "nunique"), moy=("passages", "mean"))
    ok = st[(st.jours >= min_days) & (st.moy >= min_mean)].index
    g = g[g["site"].isin(ok)].drop(columns="capteurs")
    # dernier jour : on le retire s'il est incomplet (moins de 90 % des sites)
    n = g.groupby("date")["site"].nunique()
    full = n[n >= 0.9 * len(ok)].index
    g = g[g["date"].isin(full)]
    return g.reset_index(drop=True), st.loc[ok]

if __name__ == "__main__":
    g, st = load_clean()
    g.to_csv("data/sites_quotidiens.csv", index=False)
    print(len(g), "lignes,", g.site.nunique(), "sites,", g.date.min().date(), "->", g.date.max().date())
