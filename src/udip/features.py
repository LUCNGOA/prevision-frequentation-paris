"""Feature engineering site × jour (analytics.site_day_features et matrices d'entraînement/prévision).

Règle anti-fuite (horizon H = 7) : pour prévoir le jour t, on n'utilise que des fréquentations
observées jusqu'à t-7. Les retards 7/14/21/28 et les moyennes décalées de 7 jours respectent la règle ;
`lag1` est calculé pour l'analyse mais **exclu du modèle** (inconnu au-delà de J+1).
Calendrier : connu à l'avance. Événements : programmés à l'avance. Météo : prévision archivée pour
l'historique, prévision du jour pour le futur (jamais l'observation du jour cible).
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from udip import db
from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger(__name__)
H = 7
SCALE_COLS = ["lag7", "lag14", "lag21", "lag28", "mean7", "mean28", "same_dow_mean4"]
CALENDAR_COLS = ["day_of_week", "is_weekend", "is_holiday", "is_day_before_holiday", "is_day_after_holiday",
                 "is_bridge", "is_school_holiday", "doy_sin", "doy_cos"]
WEATHER_COLS = ["temperature_mean", "precipitation_sum", "wind_speed_max", "humidity_mean", "cloud_cover_mean"]
GEO_COLS = ["dist_center_km", "nearest_station_m", "n_stations_500m", "n_velib_500m"]
EVENT_COLS = ["n_events_1km"]
LEAKY_COLS = ["lag1"]  # stockées pour l'analyse, interdites au modèle J+7
FEATURE_DOC = {
    "lag7/14/21/28": "fréquentation du même site 7/14/21/28 jours avant",
    "lag1": "fréquentation de la veille — ANALYSE SEULEMENT (indisponible à J+2..J+7)",
    "mean7": "moyenne des jours t-13..t-7", "mean28": "moyenne des jours t-34..t-7",
    "same_dow_mean4": "moyenne des 4 mêmes jours de semaine précédents (t-7, t-14, t-21, t-28)",
    "day_of_week": "0 = lundi … 6 = dimanche", "is_weekend": "samedi ou dimanche",
    "is_holiday": "jour férié (api.gouv.fr)", "is_day_before_holiday": "veille de jour férié",
    "is_day_after_holiday": "lendemain de jour férié", "is_bridge": "pont (jour ouvré entre férié et week-end)",
    "is_school_holiday": "vacances scolaires zone C (Paris)", "doy_sin/doy_cos": "saisonnalité annuelle",
    "month": "mois (analyse)", "temperature_mean": "°C, prévision", "precipitation_sum": "mm, prévision",
    "wind_speed_max": "km/h, prévision", "humidity_mean": "%, prévision", "cloud_cover_mean": "%, prévision",
    "n_events_1km": "événements « Que faire à Paris » en cours à moins de 1 km",
    "dist_center_km": "distance à l'Hôtel de Ville", "nearest_station_m": "distance à la gare/station la plus proche",
    "n_stations_500m": "gares/stations à moins de 500 m", "n_velib_500m": "stations Vélib' à moins de 500 m",
    "level": "niveau moyen du site sur la fenêtre d'entraînement (normalisation)",
}


def model_features(use_weather: bool | None = None, use_events: bool | None = None,
                   use_calendar: bool = True, use_geo: bool = True) -> list[str]:
    s = get_settings()
    uw = s.use_weather if use_weather is None else use_weather
    ue = s.use_events if use_events is None else use_events
    cols = SCALE_COLS + ["level"]
    cols += CALENDAR_COLS if use_calendar else []
    cols += WEATHER_COLS if uw else []
    cols += EVENT_COLS if ue else []
    cols += GEO_COLS if use_geo else []
    assert not set(cols) & set(LEAKY_COLS), "fuite : variable indisponible à l'horizon de prévision"
    return cols


# ------------------------------------------------------------------ chargement
def load_panel(eligible_only: bool = True) -> pd.DataFrame:
    """Matrice jours × sites de fréquentation **propre** (anomalies et jours incomplets → NaN)."""
    q = """SELECT f.site_id, f.day, CASE WHEN f.is_complete AND NOT f.is_anomaly THEN f.footfall END AS y
           FROM ops.daily_footfall f JOIN ref.sites s USING (site_id)"""
    if eligible_only:
        q += " WHERE s.is_eligible"
    df = db.read_df(q)
    if df.empty:
        return pd.DataFrame()
    df["day"] = pd.to_datetime(df["day"])
    P = df.pivot(index="day", columns="site_id", values="y")
    return P.reindex(pd.date_range(P.index.min(), P.index.max(), freq="D"))


def lag_features(P: pd.DataFrame) -> dict[str, pd.DataFrame]:
    F = {f"lag{k}": P.shift(k) for k in (1, 7, 14, 21, 28)}
    F["mean7"] = P.shift(H).rolling(7, min_periods=4).mean()
    F["mean28"] = P.shift(H).rolling(28, min_periods=14).mean()
    F["same_dow_mean4"] = pd.concat([P.shift(7 * k) for k in range(1, 5)]).groupby(level=0).mean()
    return F


def calendar_frame(days: pd.DatetimeIndex) -> pd.DataFrame:
    cal = db.read_df("""SELECT day, day_of_week, is_weekend, is_holiday, is_bridge, is_school_holiday
                        FROM ref.calendar_days WHERE day BETWEEN :a AND :b""",
                     {"a": (days.min() - timedelta(days=1)).date(), "b": (days.max() + timedelta(days=1)).date()})
    cal["day"] = pd.to_datetime(cal["day"])
    cal = cal.set_index("day").reindex(pd.date_range(days.min() - timedelta(days=1), days.max() + timedelta(days=1)))
    hol = cal["is_holiday"].astype("boolean").fillna(False).astype(bool)
    out = pd.DataFrame(index=days)
    out["day_of_week"] = days.day_of_week
    out["is_weekend"] = days.day_of_week >= 5
    out["is_holiday"] = hol.reindex(days).values
    out["is_day_before_holiday"] = hol.shift(-1).reindex(days).fillna(False).astype(bool).values
    out["is_day_after_holiday"] = hol.shift(1).reindex(days).fillna(False).astype(bool).values
    out["is_bridge"] = cal["is_bridge"].reindex(days).astype("boolean").fillna(False).astype(bool).values
    out["is_school_holiday"] = cal["is_school_holiday"].reindex(days).astype("boolean").fillna(False).astype(bool).values
    doy = days.day_of_year.to_numpy()
    out["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    out["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    out["month"] = days.month
    return out


def weather_frame(days: pd.DatetimeIndex, origin: date | None = None) -> pd.DataFrame:
    """Météo disponible au moment de la prévision.

    Jours ≤ origine (historique) : prévision archivée. Jours > origine : dernière prévision émise au plus tard
    le jour de la prévision réelle (pas d'observation du jour cible).
    """
    w = db.read_df("SELECT day, kind, issued_on, " + ", ".join(WEATHER_COLS) + " FROM ops.weather")
    out = pd.DataFrame(index=days, columns=WEATHER_COLS + ["weather_kind"], dtype=object)
    if w.empty:
        return out.astype({c: float for c in WEATHER_COLS})
    w["day"] = pd.to_datetime(w["day"])
    hist = (w[w["kind"].isin(["historical_forecast", "synthetic"]) | (w["kind"] == "historical_forecast")]
            .sort_values("issued_on").drop_duplicates("day", keep="last").set_index("day"))
    out.loc[:, WEATHER_COLS] = hist[WEATHER_COLS].reindex(days).values
    out["weather_kind"] = np.where(hist[WEATHER_COLS[0]].reindex(days).notna(), "historical_forecast", None)
    fc = w[w["kind"] == "forecast"]
    if len(fc):
        today = date.today()
        fc = fc[pd.to_datetime(fc["issued_on"]).dt.date <= today]
        fc = fc.sort_values("issued_on").drop_duplicates("day", keep="last").set_index("day")
        cutoff = pd.Timestamp(origin) if origin else pd.Timestamp(today) - pd.Timedelta(days=1)
        future = [d for d in days if d > cutoff and d in fc.index]
        for d in future:  # au-delà de l'origine : la prévision prime (information réellement disponible)
            out.loc[d, WEATHER_COLS] = fc.loc[d, WEATHER_COLS].values
            out.loc[d, "weather_kind"] = "forecast"
    return out.astype({c: float for c in WEATHER_COLS})


def events_frame(days: pd.DatetimeIndex, sites: pd.DataFrame, radius_m: float = 1000.0) -> pd.DataFrame:
    """Nombre d'événements en cours à moins de `radius_m` de chaque site, par jour (jours × sites)."""
    from udip.transform.geography import haversine_m
    ev = db.read_df("SELECT date_start, date_end, lat, lon FROM ops.events "
                    "WHERE lat IS NOT NULL AND date_start IS NOT NULL")
    out = pd.DataFrame(0, index=days, columns=sites["site_id"].tolist(), dtype=int)
    if ev.empty or sites.empty:
        return out
    tz = get_settings().timezone
    ev["d0"] = pd.to_datetime(ev["date_start"], utc=True).dt.tz_convert(tz).dt.tz_localize(None).dt.normalize()
    ev["d1"] = pd.to_datetime(ev["date_end"].fillna(ev["date_start"]), utc=True).dt.tz_convert(tz) \
        .dt.tz_localize(None).dt.normalize()
    ev = ev[(ev["d1"] >= days.min()) & (ev["d0"] <= days.max()) & ((ev["d1"] - ev["d0"]).dt.days <= 366)]
    for sid, lat, lon in sites[["site_id", "lat", "lon"]].itertuples(index=False, name=None):
        if pd.isna(lat):
            continue
        near = ev[haversine_m(np.full(len(ev), lat), np.full(len(ev), lon), ev["lat"].to_numpy(),
                              ev["lon"].to_numpy()) <= radius_m]
        if near.empty:
            continue
        diff = pd.Series(0, index=pd.date_range(days.min(), days.max() + timedelta(days=1)))
        for d0, d1 in near[["d0", "d1"]].itertuples(index=False, name=None):
            diff[max(d0, days.min())] += 1
            diff[min(d1, days.max()) + timedelta(days=1)] -= 1
        out[sid] = diff.cumsum().reindex(days).values
    return out


def build_feature_frame(P: pd.DataFrame, extend_days: int = H, origin: date | None = None) -> pd.DataFrame:
    """Table longue site × jour avec cible `y` et toutes les variables (brutes, non normalisées)."""
    if P.empty:
        return pd.DataFrame()
    days = pd.date_range(P.index.min(), P.index.max() + timedelta(days=extend_days), freq="D")
    P = P.reindex(days)
    F = lag_features(P)
    long = P.stack(future_stack=True).rename("y").to_frame()
    for k, v in F.items():
        long[k] = v.stack(future_stack=True)
    long = long.reset_index().rename(columns={"level_0": "day"})
    long.columns = ["day", "site_id", *long.columns[2:]]
    long = long.merge(calendar_frame(days), left_on="day", right_index=True, how="left")
    long = long.merge(weather_frame(days, origin), left_on="day", right_index=True, how="left")
    geo = db.read_df("""SELECT s.site_id, s.lat, s.lon, g.arrondissement, g.dist_center_km, g.nearest_station_m,
                               g.n_stations_500m, g.n_velib_500m
                        FROM ref.sites s LEFT JOIN ref.geographic_features g USING (site_id)""")
    long = long.merge(geo.drop(columns=["lat", "lon"]), on="site_id", how="left")
    ev = events_frame(days, geo[geo["site_id"].isin(P.columns)])
    long = long.merge(ev.stack().rename("n_events_1km").reset_index().set_axis(["day", "site_id", "n_events_1km"],
                                                                              axis=1), on=["day", "site_id"], how="left")
    for c in GEO_COLS:
        long[c] = pd.to_numeric(long[c], errors="coerce")
    return long.sort_values(["site_id", "day"]).reset_index(drop=True)


def persist_features(long: pd.DataFrame, last_observed: pd.Timestamp) -> int:
    """Écrit analytics.site_day_features (historique + jours futurs) et un instantané curated/ dans MinIO."""
    from udip import lake
    cols = ["site_id", "day", "y", "lag1", "lag7", "lag14", "lag21", "lag28", "mean7", "mean28", "same_dow_mean4",
            *CALENDAR_COLS, "month", *WEATHER_COLS, "weather_kind", "n_events_1km", "arrondissement", *GEO_COLS]
    df = long[cols].copy()
    df["day"] = df["day"].dt.date
    df.loc[pd.to_datetime(df["day"]) > last_observed, ["y", "lag1"]] = np.nan
    with db.get_engine().begin() as c:
        c.exec_driver_sql("DELETE FROM analytics.site_day_features WHERE site_id NOT IN "
                          "(SELECT site_id FROM ref.sites WHERE is_eligible)")
        n = db.upsert(c, "analytics.site_day_features", df.assign(built_at=pd.Timestamp.now(tz="UTC")),
                      keys=["site_id", "day"], page_size=10000)
    stamp = date.today().isoformat()
    lake.put_parquet("curated", f"daily_site_data/build_date={stamp}/site_day_features.parquet", df,
                     source_id="udip", batch_id=stamp, extra_meta={"last_observed": str(last_observed.date())})
    return n


def build_and_persist() -> dict[str, object]:
    P = load_panel()
    if P.empty:
        return {"rows": 0}
    last = P.dropna(how="all").index.max()
    long = build_feature_frame(P, extend_days=H, origin=last.date())
    n = persist_features(long, last)
    log.info("features rows=%d sites=%d last_observed=%s", n, P.shape[1], last.date())
    return {"rows": n, "sites": int(P.shape[1]), "last_observed": str(last.date())}
