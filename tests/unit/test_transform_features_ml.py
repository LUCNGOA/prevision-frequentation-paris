"""Nettoyage causal, features sans fuite, backtest, sélection, métriques, dérive, géographie."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from tests.conftest import synthetic_long
from udip.features import LEAKY_COLS, lag_features, model_features
from udip.ml.backtest import interval_quantiles, make_folds, run_backtest
from udip.ml.metrics import metrics, tercile_accuracy
from udip.ml.models import BY_NAME, fit
from udip.ml.monitoring import psi
from udip.ml.train import decide_promotion
from udip.transform.geography import compute_site_geo, haversine_m, zone_type
from udip.transform.mobility import aggregate_sites, flag_quality, select_by_priority


# ------------------------------------------------------------------ nettoyage / harmonisation
def _counters(days: int = 60) -> pd.DataFrame:
    d = pd.date_range("2025-01-01", periods=days)
    rows = []
    for s in ("A", "B", "C"):
        for ch in ("1", "2"):
            rows.append(pd.DataFrame({"site_id": s, "counter_id": f"{s}-{ch}", "day": d, "count": 500.0,
                                      "n_hours": 24, "source_id": "paris_bike_counts_archive"}))
    return pd.concat(rows, ignore_index=True)


def test_source_priority_never_mixes_sources() -> None:
    cd = _counters(3)
    live = cd[cd["site_id"] == "A"].assign(counter_id="A-99", count=9999.0, source_id="paris_bike_counts_live")
    out = aggregate_sites(pd.concat([cd, live]))
    a = out[out["site_id"] == "A"]
    assert (a["footfall"] == 1000.0).all() and (a["source_id"] == "paris_bike_counts_archive").all()
    assert len(select_by_priority(live)) == len(live)  # seule source → conservée


def test_flags_are_causal_future_changes_do_not_affect_past() -> None:
    cd = _counters(60)
    base = flag_quality(aggregate_sites(cd))
    mod = cd.copy()
    mod.loc[mod["day"] >= "2025-02-15", "count"] = 1.0  # le futur s'effondre
    after = flag_quality(aggregate_sites(mod))
    past = base["day"] < "2025-02-15"
    cols = ["is_complete", "is_anomaly", "expected_counters"]
    pd.testing.assert_frame_equal(base.loc[past, cols].reset_index(drop=True),
                                  after.loc[after["day"] < "2025-02-15", cols].reset_index(drop=True))
    assert after.loc[after["day"] == "2025-02-15", "anomaly_reason"].eq("network_outage").all()


def test_missing_channel_or_hours_marks_incomplete() -> None:
    cd = _counters(30)
    cd = cd[~((cd["counter_id"] == "B-2") & (cd["day"] == "2025-01-20"))]
    cd.loc[(cd["counter_id"] == "C-1") & (cd["day"] == "2025-01-21"), "n_hours"] = 12
    f = flag_quality(aggregate_sites(cd)).set_index(["site_id", "day"])
    assert not f.loc[("B", pd.Timestamp("2025-01-20")), "is_complete"]
    assert not f.loc[("C", pd.Timestamp("2025-01-21")), "is_complete"]
    assert f.loc[("A", pd.Timestamp("2025-01-20")), "is_complete"]


# ------------------------------------------------------------------ features & fuite temporelle
def test_model_features_exclude_leaky_lag1() -> None:
    for opts in ({}, {"use_weather": False}, {"use_calendar": False, "use_geo": False}):
        assert not set(model_features(**opts)) & set(LEAKY_COLS)


def test_lag_features_only_use_data_at_least_7_days_old() -> None:
    days = pd.date_range("2025-01-01", periods=80)
    P = pd.DataFrame({"S": np.arange(80, dtype=float)}, index=days)
    F = lag_features(P)
    t = days[60]
    P2 = P.copy()
    P2.loc[days[54]:, "S"] = -1000.0  # on modifie t-6 … fin : les variables du jour t ne doivent pas bouger
    F2 = lag_features(P2)
    for k in ("lag7", "lag14", "lag21", "lag28", "mean7", "mean28", "same_dow_mean4"):
        assert F[k].loc[t, "S"] == F2[k].loc[t, "S"], k
    assert F["lag7"].loc[t, "S"] == 53 and F["same_dow_mean4"].loc[t, "S"] == np.mean([53, 46, 39, 32])


def test_folds_leave_a_horizon_gap() -> None:
    folds = make_folds(pd.Timestamp("2026-12-13"), 4, 28)
    assert folds[-1].test_end == pd.Timestamp("2026-12-13")
    for f in folds:
        assert (f.test_start - f.train_end).days == 7
    assert all(a.test_end < b.test_start for a, b in zip(folds, folds[1:], strict=False))


# ------------------------------------------------------------------ modèles
def test_backtest_runs_and_learned_model_beats_naive(long_frame: pd.DataFrame) -> None:
    specs = [BY_NAME[n] for n in ("naive_lag7", "seasonal_mean4", "ridge", "hgb")]
    bt = run_backtest(long_frame, specs, n_folds=2, fold_days=28)
    s = bt.summary.set_index("model_name")
    assert set(s.index) == {"naive_lag7", "seasonal_mean4", "ridge", "hgb"}
    assert s.loc["hgb", "wape"] < s.loc["naive_lag7", "wape"]
    assert bt.predictions[[sp.name for sp in specs]].notna().all().all()  # mêmes cases pour tous
    q = interval_quantiles(bt.predictions, "hgb")
    assert q["all"][0] < 1 < q["all"][1]


def test_fitted_model_predicts_non_negative_in_original_scale(long_frame: pd.DataFrame) -> None:
    m = fit(BY_NAME["random_forest"], long_frame[long_frame["day"] < "2024-12-01"])
    p = m.predict(long_frame[long_frame["day"] >= "2024-12-01"].dropna(subset=["lag7"]))
    assert (p >= 0).all() and 300 < np.median(p) < 5000


def test_training_ignores_future_rows() -> None:
    long = synthetic_long(n_days=200)
    cut = pd.Timestamp("2024-06-01")
    a = fit(BY_NAME["hgb"], long[long["day"] <= cut])
    long2 = long.copy()
    long2.loc[long2["day"] > cut, "y"] = 1e9
    b = fit(BY_NAME["hgb"], long2[long2["day"] <= cut])
    test = long[long["day"] > cut].dropna(subset=["lag7"]).head(50)
    np.testing.assert_allclose(a.predict(test), b.predict(test))


@pytest.mark.parametrize("cand,base,prod,ok", [
    (15.0, 17.0, None, True), (17.5, 17.0, None, False), (16.0, 17.0, 15.9, True), (16.5, 17.0, 15.9, False)])
def test_promotion_rule(cand: float, base: float, prod: float | None, ok: bool) -> None:
    assert decide_promotion(cand, base, prod, 0.02)[0] is ok


def test_metrics_definitions() -> None:
    m = metrics(np.array([100, 200]), np.array([110, 180]))
    assert m["mae"] == 15 and m["wape"] == pytest.approx(10.0) and m["bias_pct"] == pytest.approx(-10 / 3)
    acc = tercile_accuracy(pd.DataFrame({"site_id": ["a", "a"], "y_true": [1, 9], "y_pred": [2, 8]}),
                           pd.DataFrame({"site_id": ["a"], "q33": [3], "q66": [6]}))
    assert acc == 1.0


def test_psi_separates_drift_from_noise() -> None:
    rng = np.random.default_rng(0)
    ref = rng.normal(0, 1, 5000)
    assert psi(ref, rng.normal(0, 1, 500)) < 0.05
    assert psi(ref, rng.normal(1.5, 1, 500)) > 0.25


# ------------------------------------------------------------------ géographie
def test_geo_features() -> None:
    assert haversine_m(np.array(48.8566), np.array(2.3522), np.array(48.8566), np.array(2.3522)) == 0
    assert 1000 < haversine_m(np.array(48.8566), np.array(2.3522), np.array(48.8656), np.array(2.3522)) < 1010
    square = {"type": "Polygon", "coordinates": [[[2.30, 48.80], [2.40, 48.80], [2.40, 48.90], [2.30, 48.90],
                                                  [2.30, 48.80]]]}
    arr = pd.DataFrame({"arrondissement": [4], "name": ["4e"], "geometry": [json.dumps(square)]})
    st = pd.DataFrame({"name": ["G1", "G2", "V"], "kind": ["rail", "rail", "velib"], "lat": [48.857, 48.87, 48.857],
                       "lon": [2.352, 2.36, 2.353]})
    g = compute_site_geo(pd.DataFrame({"site_id": ["s"], "lat": [48.8566], "lon": [2.3522]}), arr, st).iloc[0]
    assert g["arrondissement"] == 4 and g["n_stations_500m"] == 1 and g["n_velib_500m"] == 1
    assert g["nearest_station"] == "G1" and zone_type(g["dist_center_km"]) == "centre"
