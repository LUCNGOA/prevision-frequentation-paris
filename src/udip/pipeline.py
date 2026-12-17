"""Étapes du pipeline, appelables sans Prefect (CLI, tests) et encapsulées par les flows Prefect.

1. ingestion (+ stockage brut)   2-6. nettoyage, harmonisation, contrôle qualité, chargement PostgreSQL
7. features                       8-10. entraînement, évaluation, MLflow       11. prévisions
12. le dashboard lit PostgreSQL : il est à jour dès la fin de l'étape 11.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from udip import db, features, ingestion, quality
from udip.config import get_settings
from udip.connectors.base import Connector
from udip.logging_utils import get_logger
from udip.orchestration.runlog import RunContext

log = get_logger(__name__)


def connectors() -> dict[str, Connector]:
    """Connecteurs actifs selon DATA_MODE (clé = source_id)."""
    from udip.connectors.offline import SnapshotConnector, SyntheticConnector
    if get_settings().is_demo:
        return {"synthetic_demo": SyntheticConnector()}
    from udip.connectors.calendar import HolidaysConnector, SchoolHolidaysConnector
    from udip.connectors.events import EventsConnector
    from udip.connectors.geography import ArrondissementsConnector, StationsConnector, VelibConnector
    from udip.connectors.mobility import ArchiveConnector, MobilityConnector
    from udip.connectors.weather import WeatherConnector, WeatherForecastConnector
    cs: list[Connector] = [MobilityConnector(), ArchiveConnector(), WeatherConnector(), WeatherForecastConnector(),
                           HolidaysConnector(), SchoolHolidaysConnector(), EventsConnector(),
                           ArrondissementsConnector(), StationsConnector(), VelibConnector(), SnapshotConnector()]
    return {c.source_id: c for c in cs}


INGEST_ORDER = ["paris_bike_counts_live", "paris_bike_counts_archive", "open_meteo_historical_forecast",
                "open_meteo_forecast", "gouv_jours_feries", "education_school_holidays", "paris_events",
                "paris_arrondissements", "idfm_stations", "velib_stations", "synthetic_demo"]


def ingest_source(source_id: str) -> list[dict[str, Any]]:
    c = connectors()[source_id]
    return [b.__dict__ for b in ingestion.ingest(c)]


def snapshot_fallback_if_needed(results: dict[str, list[dict[str, Any]]]) -> bool:
    """Si le flux Paris a échoué ET que la base ne contient aucun comptage : charge l'instantané réel figé."""
    live = results.get("paris_bike_counts_live", [])
    failed = any(b["status"] == "failed" for b in live)
    if not failed or get_settings().is_demo:
        return False
    if db.scalar("SELECT count(*) FROM ops.counter_daily") or db.scalar(
            "SELECT count(*) FROM meta.ingestion_history WHERE status='success' AND "
            "source_id IN ('paris_bike_counts_live','paris_bike_counts_archive','paris_bike_counts_snapshot')"):
        return False
    log.warning("flux Paris injoignable et base vide : chargement de l'instantané réel figé (secours)")
    results["paris_bike_counts_snapshot"] = ingest_source("paris_bike_counts_snapshot")
    db.raise_alert("warning", "ingestion", "Source mobilité injoignable : instantané figé du 13/12/2026 chargé",
                   {"live": live})
    return True


def step_quality(ctx: RunContext, suites: list[str]) -> dict[str, int]:
    with ctx.task(f"quality:{'+'.join(suites)}") as t:
        res = quality.run_checks(suites, run_id=ctx.run_id)
        t["rows"] = len(res)
    return {s: sum(r.status == s for r in res) for s in ("pass", "warn", "fail")}


def step_prepare(ctx: RunContext) -> dict[str, Any]:
    from udip.transform.geography import build_geographic_features
    from udip.transform.mobility import build_daily_footfall
    out: dict[str, Any] = {}
    with ctx.task("process_pending_batches") as t:
        res = ingestion.process_pending(connectors())
        t["rows"] = len(res)
        out["batches"] = {s: sum(r.status == s for r in res) for s in ("processed", "failed")}
    with ctx.task("build_daily_footfall") as t:
        out["footfall"] = build_daily_footfall()
        t["rows"] = out["footfall"]["rows"]
    with ctx.task("build_geographic_features") as t:
        t["rows"] = out["geo_sites"] = build_geographic_features()
    with ctx.task("build_features") as t:
        out["features"] = features.build_and_persist()
        t["rows"] = out["features"].get("rows")
    out["quality"] = step_quality(ctx, ["footfall", "weather", "calendar", "events_geo"])
    return out


def ingest_key() -> str:
    return f"ingest:{date.today().isoformat()}"


def prepare_key() -> str:
    last = db.scalar("SELECT max(finished_at) FROM meta.ingestion_history WHERE status='success'")
    # les lots encore en attente (échec transitoire) changent la clé : ils seront retraités
    pend = db.scalar("SELECT count(*) || '-' || coalesce(sum(processing_attempts), 0) FROM meta.ingestion_history "
                     "WHERE processing_status='pending'")
    return f"prepare:{last.isoformat() if last else 'none'}:{pend}"


def train_key() -> str:
    y, w, _ = date.today().isocalendar()
    return f"train:{y}-W{w:02d}"
