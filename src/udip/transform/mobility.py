"""Nettoyage et harmonisation des comptages : compteur × jour → site × jour (ops.daily_footfall).

Règles (toutes **causales** : un jour n'est jugé qu'avec les jours précédents, contrairement à la
médiane centrée de la v0 qui utilisait le futur) :

1. Priorité de source par site × jour : archive > flux courant > instantané (les identifiants de
   canaux diffèrent entre sources ; on ne mélange donc jamais deux sources pour un même site-jour).
2. Complétude : tous les canaux attendus présents (max glissant 28 j des canaux observés) et
   ≥ 90 % des heures reçues quand le nombre d'heures est connu.
3. Anomalies site : chute < 10 % ou pic > 4× la médiane des 28 jours précédents (≥ 7 jours valides).
4. Panne réseau : ≥ 50 % des sites en chute le même jour → tous les sites marqués.
Les données brutes (ops.counter_daily, raw/) ne sont jamais modifiées : tout est recalculable.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import text

from udip import db
from udip.config import get_settings
from udip.connectors.mobility import SOURCE_PRIORITY
from udip.contracts import SITE_DAILY
from udip.logging_utils import get_logger

log = get_logger(__name__)
DROP_RATIO, SPIKE_RATIO, NETWORK_SHARE = 0.10, 4.0, 0.5
PRIORITY = {**SOURCE_PRIORITY, "synthetic_demo": 4}


def select_by_priority(cd: pd.DataFrame) -> pd.DataFrame:
    """Garde, pour chaque site × jour, uniquement les canaux de la source la plus prioritaire."""
    cd = cd.assign(prio=cd["source_id"].map(PRIORITY).fillna(0))
    best = cd.groupby(["site_id", "day"])["prio"].transform("max")
    return cd[cd["prio"] == best]


def aggregate_sites(cd: pd.DataFrame) -> pd.DataFrame:
    cd = select_by_priority(cd)
    grp = cd.groupby(["site_id", "day"])
    g = grp.agg(footfall=("count", "sum"), n_counters=("counter_id", "nunique"), source_id=("source_id", "first"))
    g["hours"] = grp["n_hours"].sum(min_count=1).astype(float)
    return g.reset_index().sort_values(["site_id", "day"]).reset_index(drop=True)


def flag_quality(g: pd.DataFrame) -> pd.DataFrame:
    """Ajoute expected_counters, is_complete, is_anomaly, anomaly_reason (règles causales)."""
    out = []
    for _, s in g.groupby("site_id", sort=False):
        s = s.set_index(pd.DatetimeIndex(s["day"])).sort_index()
        exp = s["n_counters"].rolling("28D").max().astype(int)
        hours_ok = s["hours"].isna() | (s["hours"] >= 0.9 * 24 * s["n_counters"])
        complete = (s["n_counters"] >= exp) & hours_ok
        valid = s["footfall"].where(complete)
        ref = valid.shift(1).rolling("28D", min_periods=7).median()
        drop = (s["footfall"] < DROP_RATIO * ref) & ref.notna()
        spike = (s["footfall"] > SPIKE_RATIO * ref) & ref.notna()
        s = s.assign(expected_counters=exp.values, is_complete=complete.values, drop=drop.values,
                     spike=spike.values)
        out.append(s.reset_index(drop=True))
    r = pd.concat(out, ignore_index=True)
    share = r.groupby("day")["drop"].transform("mean")
    n_sites = r.groupby("day")["site_id"].transform("count")
    network = (share >= NETWORK_SHARE) & (n_sites >= 3)
    reason = np.select([network, r["drop"], r["spike"]], ["network_outage", "site_drop", "site_spike"], default=None)
    r["anomaly_reason"] = pd.Series(reason, index=r.index).replace({"None": None})
    r["is_anomaly"] = r["anomaly_reason"].notna()
    return r


def build_daily_footfall() -> dict[str, int]:
    """Recalcule ops.daily_footfall et les statistiques de ref.sites depuis ops.counter_daily."""
    cd = db.read_df("""SELECT c.site_id, d.counter_id, d.day, d.count, d.n_hours, d.source_id
                       FROM ops.counter_daily d JOIN ref.counters c USING (counter_id)""")
    if cd.empty:
        log.warning("aucun comptage en base")
        return {"rows": 0, "sites": 0}
    cd["day"] = pd.to_datetime(cd["day"])
    r = flag_quality(aggregate_sites(cd))
    r["day"] = r["day"].dt.date
    r["is_synthetic"] = r["source_id"].eq("synthetic_demo")
    out = SITE_DAILY.enforce(r[SITE_DAILY.column_names + []].assign(
        n_counters=r["n_counters"].astype(int), expected_counters=r["expected_counters"].astype(int),
        is_complete=r["is_complete"].astype(bool), is_anomaly=r["is_anomaly"].astype(bool)))
    out = out.assign(is_synthetic=r["is_synthetic"].values)
    s = get_settings()
    with db.get_engine().begin() as c:
        n = db.upsert(c, "ops.daily_footfall", out, keys=["site_id", "day"])
        c.execute(text("""
            WITH st AS (
              SELECT site_id, min(day) first_day, max(day) last_day,
                     count(*) FILTER (WHERE is_complete AND NOT is_anomaly) n_ok,
                     avg(footfall) FILTER (WHERE is_complete AND NOT is_anomaly) mean_daily,
                     max(expected_counters) n_counters
              FROM ops.daily_footfall GROUP BY site_id),
            mx AS (SELECT max(day) d FROM ops.daily_footfall)
            UPDATE ref.sites s SET first_day = st.first_day, last_day = st.last_day, mean_daily = st.mean_daily,
                   n_counters = st.n_counters,
                   is_active = st.last_day >= (SELECT d FROM mx) - 14,
                   is_eligible = st.n_ok >= :md AND coalesce(st.mean_daily, 0) >= :mm
                                 AND st.last_day >= (SELECT d FROM mx) - 14,
                   updated_at = now()
            FROM st WHERE st.site_id = s.site_id"""), {"md": s.min_site_days, "mm": s.min_site_mean})
    stats = {"rows": n, "sites": int(out["site_id"].nunique()), "anomalies": int(out["is_anomaly"].sum()),
             "incomplete": int((~out["is_complete"]).sum())}
    log.info("daily_footfall rebuilt %s", stats)
    return stats
