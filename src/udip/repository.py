"""Requêtes de lecture partagées par l'API, le dashboard et l'exporteur Prometheus (une seule source de SQL)."""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
import requests

from udip import db
from udip.config import get_settings


def sites(eligible_only: bool = False) -> pd.DataFrame:
    q = """SELECT s.site_id, s.name, s.lat, s.lon, s.n_counters, s.first_day, s.last_day, s.mean_daily,
                  s.is_active, s.is_eligible, s.segment, s.source_id, s.is_synthetic,
                  g.arrondissement, g.zone_type, g.dist_center_km, g.nearest_station, g.nearest_station_m,
                  g.n_stations_500m, g.n_velib_500m
           FROM ref.sites s LEFT JOIN ref.geographic_features g USING (site_id)"""
    if eligible_only:
        q += " WHERE s.is_eligible"
    return db.read_df(q + " ORDER BY s.mean_daily DESC NULLS LAST")


def site(site_id: str) -> dict[str, Any] | None:
    df = db.read_df("""SELECT s.*, g.arrondissement, g.arrondissement_name, g.zone_type, g.dist_center_km,
                              g.nearest_station, g.nearest_station_m, g.n_stations_500m, g.n_velib_500m
                       FROM ref.sites s LEFT JOIN ref.geographic_features g USING (site_id)
                       WHERE s.site_id = :s""", {"s": site_id})
    if df.empty:
        return None
    out = df.iloc[0].to_dict()
    out["counters"] = db.read_df("SELECT counter_id, name, installation_date, first_day, last_day "
                                 "FROM ref.counters WHERE site_id=:s ORDER BY counter_id", {"s": site_id}) \
        .to_dict(orient="records")
    return out


def historical(site_id: str | None, start: date | None, end: date | None, limit: int = 20000) -> pd.DataFrame:
    q = """SELECT site_id, site_name, day, footfall, is_complete, is_anomaly, is_synthetic, is_holiday,
                  is_school_holiday, temperature_mean, precipitation_sum
           FROM analytics.v_site_daily WHERE (CAST(:s AS text) IS NULL OR site_id = :s)
             AND (CAST(:a AS date) IS NULL OR day >= :a) AND (CAST(:b AS date) IS NULL OR day <= :b)
           ORDER BY day DESC, site_id LIMIT :l"""
    return db.read_df(q, {"s": site_id, "a": start, "b": end, "l": limit})


def network_daily() -> pd.DataFrame:
    """Total quotidien sur les sites éligibles, jours valides seulement (agrégation SQL)."""
    return db.read_df("""SELECT f.day, sum(f.footfall) AS total, count(*) AS n_sites,
                                bool_or(c.is_holiday) AS is_holiday, max(w.temperature_mean) AS temperature_mean,
                                max(w.precipitation_sum) AS precipitation_sum
                         FROM ops.daily_footfall f JOIN ref.sites s USING (site_id)
                         LEFT JOIN ref.calendar_days c ON c.day = f.day
                         LEFT JOIN ops.weather w ON w.day = f.day AND w.kind = 'historical_forecast'
                         WHERE s.is_eligible AND f.is_complete AND NOT f.is_anomaly
                         GROUP BY f.day ORDER BY f.day""")


def forecasts(site_id: str | None = None, origin: date | None = None) -> pd.DataFrame:
    q = """SELECT f.model_version, f.origin_day, f.site_id, s.name AS site_name, f.target_day, f.horizon, f.yhat,
                  f.yhat_lower, f.yhat_upper, f.weather_kind, d.footfall AS actual, f.created_at
           FROM ml.forecasts f JOIN ref.sites s USING (site_id)
           LEFT JOIN ops.daily_footfall d ON d.site_id = f.site_id AND d.day = f.target_day AND NOT d.is_anomaly
           WHERE f.model_version = (SELECT model_version FROM ml.model_versions WHERE status='production')
             AND f.origin_day = COALESCE(CAST(:o AS date), (SELECT max(origin_day) FROM ml.forecasts
                   WHERE model_version = (SELECT model_version FROM ml.model_versions WHERE status='production')))
             AND (CAST(:s AS text) IS NULL OR f.site_id = :s)
           ORDER BY f.site_id, f.target_day"""
    return db.read_df(q, {"s": site_id, "o": origin})


def model_versions() -> pd.DataFrame:
    return db.read_df("""SELECT model_version, model_name, algorithm, status, backtest_wape, backtest_mae,
                                backtest_rmse, backtest_bias, baseline_wape, train_start, train_end, n_train_rows,
                                decision_reason, mlflow_run_id, mlflow_version, created_at, promoted_at,
                                params->>'tercile_accuracy' AS tercile_accuracy
                         FROM ml.model_versions ORDER BY created_at DESC""")


def latest_training_run() -> str | None:
    return db.scalar("SELECT run_id::text FROM ml.training_runs WHERE status='success' ORDER BY started_at DESC "
                     "LIMIT 1")


def backtest_metrics(run_id: str | None = None, scope: str | None = None) -> pd.DataFrame:
    run_id = run_id or latest_training_run()
    if run_id is None:
        return pd.DataFrame()
    return db.read_df("""SELECT model_name, scope, scope_value, n, mae, rmse, wape, bias_pct
                         FROM ml.backtest_metrics WHERE run_id = CAST(:r AS uuid)
                           AND (CAST(:sc AS text) IS NULL OR scope = :sc)
                         ORDER BY model_name, scope, scope_value""", {"r": run_id, "sc": scope})


def backtest_predictions(model_name: str, run_id: str | None = None) -> pd.DataFrame:
    run_id = run_id or latest_training_run()
    if run_id is None:
        return pd.DataFrame()
    return db.read_df("""SELECT p.site_id, p.day, p.fold, p.y_true, p.y_pred, c.is_holiday, c.is_weekend
                         FROM ml.backtest_predictions p LEFT JOIN ref.calendar_days c USING (day)
                         WHERE p.run_id = CAST(:r AS uuid) AND p.model_name = :m""", {"r": run_id, "m": model_name})


def feature_importance(run_id: str | None = None) -> pd.DataFrame:
    run_id = run_id or latest_training_run()
    if run_id is None:
        return pd.DataFrame()
    return db.read_df("""SELECT model_name, feature, importance, importance_std FROM ml.feature_importance
                         WHERE run_id = CAST(:r AS uuid) ORDER BY importance DESC""", {"r": run_id})


def training_runs(limit: int = 30) -> pd.DataFrame:
    return db.read_df("""SELECT run_id::text, started_at, finished_at, status, data_start, data_end, n_sites, n_rows,
                                decision, notes, mlflow_run_id FROM ml.training_runs
                         ORDER BY started_at DESC LIMIT :l""", {"l": limit})


def data_quality(latest_only: bool = True) -> pd.DataFrame:
    if latest_only:
        return db.read_df("""SELECT dataset, check_name, dimension, status, observed_value, threshold, details,
                                    checked_at FROM meta.v_latest_quality ORDER BY status DESC, dataset""")
    return db.read_df("""SELECT dataset, check_name, dimension, status, observed_value, checked_at
                         FROM meta.data_quality_results ORDER BY checked_at DESC LIMIT 2000""")


def source_status() -> pd.DataFrame:
    return db.read_df("""SELECT v.*, d.url, d.update_frequency, d.granularity, d.license, d.limitations,
                                d.history_available, d.acquisition_method
                         FROM meta.v_source_status v JOIN ref.data_sources d USING (source_id)
                         ORDER BY v.is_synthetic, v.source_id""")


def ingestion_history(limit: int = 200) -> pd.DataFrame:
    return db.read_df("""SELECT batch_id::text, source_id, dataset, started_at, status, bytes, n_records,
                                processing_status, n_loaded, raw_object_key, error, processing_error
                         FROM meta.ingestion_history ORDER BY started_at DESC LIMIT :l""", {"l": limit})


def pipeline_runs(limit: int = 100) -> pd.DataFrame:
    return db.read_df("""SELECT run_id::text, flow_name, trigger, status, started_at, finished_at,
                                extract(epoch FROM finished_at - started_at) AS duration_s, run_key, error
                         FROM meta.pipeline_runs ORDER BY started_at DESC LIMIT :l""", {"l": limit})


def task_runs(run_id: str) -> pd.DataFrame:
    return db.read_df("""SELECT task_name, status, attempts, started_at,
                                extract(epoch FROM finished_at - started_at) AS duration_s, rows, error
                         FROM meta.task_runs WHERE run_id = CAST(:r AS uuid) ORDER BY started_at""", {"r": run_id})


def alerts(limit: int = 50) -> pd.DataFrame:
    return db.read_df("SELECT created_at, severity, source, message FROM meta.alerts ORDER BY created_at DESC "
                      "LIMIT :l", {"l": limit})


def monitoring(limit: int = 200) -> pd.DataFrame:
    return db.read_df("""SELECT checked_at, kind, subject, value, threshold, status, details FROM ml.monitoring
                         ORDER BY checked_at DESC LIMIT :l""", {"l": limit})


def overview() -> dict[str, Any]:
    q = {
        "n_sites": "SELECT count(*) FROM ref.sites WHERE is_eligible",
        "n_sites_total": "SELECT count(*) FROM ref.sites",
        "n_sources": "SELECT count(*) FROM ref.data_sources WHERE NOT is_synthetic",
        "n_sources_ok": """SELECT count(*) FROM meta.v_source_status WHERE last_status IN ('success','no_new_data')
                           AND NOT is_synthetic""",
        "last_ingestion": "SELECT max(finished_at) FROM meta.ingestion_history WHERE status IN ('success','no_new_data')",
        "last_observed_day": "SELECT max(day) FROM ops.daily_footfall",
        "first_observed_day": "SELECT min(day) FROM ops.daily_footfall",
        "last_forecast_at": "SELECT max(created_at) FROM ml.forecasts",
        "last_forecast_origin": "SELECT max(origin_day) FROM ml.forecasts",
        "production_model": "SELECT model_version FROM ml.model_versions WHERE status='production'",
        "production_wape": "SELECT backtest_wape FROM ml.model_versions WHERE status='production'",
        "baseline_wape": "SELECT baseline_wape FROM ml.model_versions WHERE status='production'",
        "footfall_rows": "SELECT count(*) FROM ops.daily_footfall",
        "dq_fail": "SELECT count(*) FROM meta.v_latest_quality WHERE status='fail'",
        "dq_warn": "SELECT count(*) FROM meta.v_latest_quality WHERE status='warn'",
        "failed_runs_7d": "SELECT count(*) FROM meta.pipeline_runs WHERE status='failed' "
                          "AND started_at > now() - interval '7 days'",
        "synthetic": "SELECT bool_or(is_synthetic) FROM ref.sites",
        "next_7d_total": """SELECT sum(yhat) FROM ml.v_latest_forecasts""",
    }
    return {k: db.scalar(v) for k, v in q.items()}


# ------------------------------------------------------------------ services externes
SERVICES = {
    "postgres": None, "minio": "http://{minio}/minio/health/live", "prefect": "{prefect}/health",
    "mlflow": "{mlflow}/health", "prometheus": "{prometheus}/-/ready", "api": "{api}/health",
}


def service_health() -> list[dict[str, Any]]:
    s = get_settings()
    urls = {"minio": f"http://{s.minio_endpoint}/minio/health/live",
            "prefect": f"{(s.prefect_api_url or '').rstrip('/')}/health" if s.prefect_api_url else None,
            "mlflow": f"{s.mlflow_tracking_uri.rstrip('/')}/health" if s.mlflow_tracking_uri else None,
            "prometheus": f"{s.prometheus_url.rstrip('/')}/-/ready" if s.prometheus_url else None}
    out = []
    try:
        db.scalar("SELECT 1")
        out.append({"service": "postgres", "status": "up", "detail": "SELECT 1 ok"})
    except Exception as exc:
        out.append({"service": "postgres", "status": "down", "detail": str(exc)[:200]})
    for name, url in urls.items():
        if not url:
            out.append({"service": name, "status": "not_configured", "detail": ""})
            continue
        try:
            r = requests.get(url, timeout=2)
            out.append({"service": name, "status": "up" if r.status_code == 200 else "degraded",
                        "detail": f"HTTP {r.status_code}"})
        except requests.RequestException as exc:
            optional = name in ("mlflow", "prometheus")
            out.append({"service": name, "status": "not_started" if optional else "down",
                        "detail": type(exc).__name__ + (" (profil optionnel)" if optional else "")})
    return out


def prefect_schedule() -> pd.DataFrame:
    """Prochaines exécutions planifiées (API Prefect) ; vide si Prefect injoignable."""
    url = get_settings().prefect_api_url
    if not url:
        return pd.DataFrame()
    try:
        r = requests.post(f"{url.rstrip('/')}/flow_runs/filter", timeout=4,
                          json={"flow_runs": {"state": {"type": {"any_": ["SCHEDULED"]}}},
                                "sort": "EXPECTED_START_TIME_ASC", "limit": 20})
        r.raise_for_status()
        rows = [{"name": x.get("name"), "deployment_id": x.get("deployment_id"),
                 "expected_start_time": x.get("expected_start_time"), "state": x.get("state_name")} for x in r.json()]
        deps = requests.post(f"{url.rstrip('/')}/deployments/filter", json={"limit": 50}, timeout=4).json()
        names = {d["id"]: d["name"] for d in deps}
        df = pd.DataFrame(rows)
        if len(df):
            df["deployment"] = df["deployment_id"].map(names)
        return df
    except (requests.RequestException, ValueError):
        return pd.DataFrame()
