"""Fixtures communes. Toutes les données de test sont SYNTHÉTIQUES (générateur à graine fixe) : aucun test
unitaire ne dépend d'Internet ni d'un service."""
from __future__ import annotations

import os
from datetime import date

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("DATA_MODE", "demo")


def synthetic_long(n_days: int = 420, n_sites: int = 4, seed: int = 0) -> pd.DataFrame:
    """Table longue site × jour au format de features.build_feature_frame, sans base de données."""
    from udip.features import lag_features
    rng = np.random.default_rng(seed)
    days = pd.date_range("2024-01-01", periods=n_days, freq="D")
    holidays = {pd.Timestamp(d) for d in ["2024-01-01", "2024-04-01", "2024-05-01", "2024-05-08", "2024-05-09",
                                          "2024-05-20", "2024-07-14", "2024-08-15", "2024-11-01", "2024-11-11",
                                          "2024-12-25", "2025-01-01"]}
    is_hol = np.array([d in holidays for d in days])
    P = pd.DataFrame(index=days)
    for i in range(n_sites):
        base = 1000 * (i + 1)
        we = np.where(days.day_of_week >= 5, 0.5 + 0.2 * i, 1.0)
        season = 1 + 0.2 * np.sin(2 * np.pi * days.day_of_year.to_numpy() / 365.25)
        P[f"S{i}"] = (base * we * season * np.where(is_hol, 0.5, 1.0) * rng.lognormal(0, 0.05, n_days)).round()
    F = lag_features(P)
    long = P.stack().rename("y").to_frame()
    for k, v in F.items():
        long[k] = v.stack(future_stack=True)
    long = long.reset_index()
    long.columns = ["day", "site_id", *long.columns[2:]]
    d = pd.DatetimeIndex(long["day"])
    long["day_of_week"] = d.day_of_week
    long["is_weekend"] = d.day_of_week >= 5
    long["is_holiday"] = long["day"].isin(holidays)
    long["is_day_before_holiday"] = (long["day"] + pd.Timedelta(days=1)).isin(holidays)
    long["is_day_after_holiday"] = (long["day"] - pd.Timedelta(days=1)).isin(holidays)
    long["is_bridge"] = False
    long["is_school_holiday"] = d.month.isin([7, 8])
    long["doy_sin"] = np.sin(2 * np.pi * d.day_of_year / 365.25)
    long["doy_cos"] = np.cos(2 * np.pi * d.day_of_year / 365.25)
    long["month"] = d.month
    for c, v in {"temperature_mean": 12.0, "precipitation_sum": 1.0, "wind_speed_max": 15.0, "humidity_mean": 70.0,
                 "cloud_cover_mean": 50.0}.items():
        long[c] = v + rng.normal(0, 1, len(long))
    long["n_events_1km"] = 0
    for c in ("dist_center_km", "nearest_station_m", "n_stations_500m", "n_velib_500m"):
        long[c] = long["site_id"].str[1:].astype(float) + 1
    return long


@pytest.fixture
def long_frame() -> pd.DataFrame:
    return synthetic_long()


@pytest.fixture
def today() -> date:
    return date(2026, 12, 17)
