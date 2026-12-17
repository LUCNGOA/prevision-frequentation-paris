"""Segmentation des sites (reprise de la v0) : KMeans sur le profil hebdomadaire normalisé (hors fériés)."""
from __future__ import annotations

import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sqlalchemy import text

from udip import db

LABELS = ["Navetteurs (semaine)", "Mixtes", "Loisirs (week-end)"]


def weekly_profiles(long: pd.DataFrame) -> pd.DataFrame:
    d = long[long["y"].notna() & ~long["is_holiday"].astype(bool)]
    prof = d.groupby(["site_id", "day_of_week"])["y"].mean().unstack()
    return prof.div(prof.mean(axis=1), axis=0).dropna()


def segment_sites(long: pd.DataFrame, k: int = 3) -> tuple[pd.Series, dict[int, float]]:
    prof = weekly_profiles(long)
    if len(prof) < k + 2:
        return pd.Series(dtype=str), {}
    sil = {kk: float(silhouette_score(prof, KMeans(kk, n_init=20, random_state=0).fit_predict(prof)))
           for kk in range(2, min(7, len(prof)))}
    km = KMeans(k, n_init=50, random_state=0).fit(prof)
    cent = pd.DataFrame(km.cluster_centers_, columns=prof.columns)
    we = cent[[5, 6]].mean(axis=1) / cent[[0, 1, 2, 3, 4]].mean(axis=1)
    order = we.sort_values().index.tolist()
    names = {c: LABELS[i] if k == 3 else f"Groupe {i + 1}" for i, c in enumerate(order)}
    lab = pd.Series(km.labels_, index=prof.index).map(names)
    return lab, sil


def persist_segments(labels: pd.Series) -> int:
    with db.get_engine().begin() as c:
        for sid, seg in labels.items():
            c.execute(text("UPDATE ref.sites SET segment=:g WHERE site_id=:s"), {"g": seg, "s": sid})
    return int(len(labels))
