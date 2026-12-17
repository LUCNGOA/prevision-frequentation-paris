"""Métriques Prometheus applicatives, calculées depuis PostgreSQL à chaque collecte (exposées par l'API).

Quatre familles distinctes : infrastructure (santé des services, processus), pipelines (exécutions,
durées, ingestions), qualité des données (contrôles, fraîcheur), modèles (WAPE backtest / réalisé, dérive).
"""
from __future__ import annotations

from collections.abc import Iterator

from prometheus_client import CollectorRegistry, PlatformCollector, ProcessCollector
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from udip import db, repository
from udip.logging_utils import get_logger

log = get_logger(__name__)
REGISTRY = CollectorRegistry()
ProcessCollector(registry=REGISTRY)
PlatformCollector(registry=REGISTRY)


class PlatformCollectorDB(Collector):
    def collect(self) -> Iterator[GaugeMetricFamily]:
        up = GaugeMetricFamily("udip_service_up", "Service joignable (1) ou non (0)", labels=["service", "status"])
        for s in repository.service_health():
            up.add_metric([s["service"], s["status"]], 1.0 if s["status"] == "up" else 0.0)
        yield up
        try:
            yield from self._db_metrics()
        except Exception as exc:
            log.warning("collecte métriques DB en échec: %s", exc)

    def _db_metrics(self) -> Iterator[GaugeMetricFamily]:
        g = GaugeMetricFamily("udip_ingestion_batches", "Lots d'ingestion par source et statut",
                              labels=["source", "status"])
        for src, st, n in db.read_df("SELECT source_id, status, count(*) FROM meta.ingestion_history "
                                     "GROUP BY 1,2").itertuples(index=False, name=None):
            g.add_metric([src, st], float(n))
        yield g
        g = GaugeMetricFamily("udip_source_hours_since_success", "Heures depuis la dernière ingestion réussie",
                              labels=["source"])
        for src, h in db.read_df("SELECT source_id, extract(epoch FROM now()-last_success_at)/3600 "
                                 "FROM meta.v_source_status WHERE last_success_at IS NOT NULL").itertuples(
                                     index=False, name=None):
            g.add_metric([src], float(h))
        yield g
        runs = db.read_df("""SELECT DISTINCT ON (flow_name) flow_name, status,
                                    extract(epoch FROM coalesce(finished_at, now()) - started_at) dur,
                                    extract(epoch FROM started_at) ts
                             FROM meta.pipeline_runs WHERE status <> 'skipped'
                             ORDER BY flow_name, started_at DESC""")
        st = GaugeMetricFamily("udip_pipeline_last_run_success", "Dernière exécution réussie (1) / échouée (0)",
                               labels=["flow"])
        du = GaugeMetricFamily("udip_pipeline_last_run_duration_seconds", "Durée de la dernière exécution",
                               labels=["flow"])
        ts = GaugeMetricFamily("udip_pipeline_last_run_timestamp", "Début de la dernière exécution (epoch)",
                               labels=["flow"])
        for flow, status, dur, t in runs.itertuples(index=False, name=None):
            st.add_metric([flow], 1.0 if status == "success" else 0.0)
            du.add_metric([flow], float(dur or 0))
            ts.add_metric([flow], float(t or 0))
        yield st
        yield du
        yield ts
        g = GaugeMetricFamily("udip_pipeline_runs_7d", "Exécutions sur 7 jours", labels=["flow", "status"])
        for flow, status, n in db.read_df("SELECT flow_name, status, count(*) FROM meta.pipeline_runs "
                                          "WHERE started_at > now() - interval '7 days' GROUP BY 1,2").itertuples(
                                              index=False, name=None):
            g.add_metric([flow, status], float(n))
        yield g
        g = GaugeMetricFamily("udip_data_quality_checks", "Derniers contrôles qualité par statut",
                              labels=["dimension", "status"])
        for dim, status, n in db.read_df("SELECT dimension, status, count(*) FROM meta.v_latest_quality "
                                         "GROUP BY 1,2").itertuples(index=False, name=None):
            g.add_metric([dim, status], float(n))
        yield g
        lag = db.scalar("SELECT current_date - max(day) FROM ops.daily_footfall")
        g = GaugeMetricFamily("udip_data_days_since_last_observation", "Jours depuis la dernière observation")
        g.add_metric([], float(lag) if lag is not None else float("nan"))
        yield g
        g = GaugeMetricFamily("udip_forecast_rows", "Lignes de prévision du modèle en production")
        g.add_metric([], float(db.scalar("""SELECT count(*) FROM ml.forecasts WHERE model_version =
                                            (SELECT model_version FROM ml.model_versions WHERE status='production')""")
                               or 0))
        yield g
        prod = db.read_df("SELECT model_version, backtest_wape, baseline_wape FROM ml.model_versions "
                          "WHERE status='production'")
        g = GaugeMetricFamily("udip_model_backtest_wape", "WAPE de backtest (%)", labels=["model_version", "kind"])
        for v, w, b in prod.itertuples(index=False, name=None):
            g.add_metric([v, "production"], float(w))
            g.add_metric([v, "best_baseline"], float(b))
        yield g
        mon = db.read_df("""SELECT DISTINCT ON (kind, subject) kind, subject, value, status FROM ml.monitoring
                            ORDER BY kind, subject, checked_at DESC""")
        g = GaugeMetricFamily("udip_model_monitoring_value", "Dernière valeur de suivi (PSI ou WAPE réalisé)",
                              labels=["kind", "subject", "status"])
        for k, s, v, status in mon.itertuples(index=False, name=None):
            if v is not None:
                g.add_metric([k, s, status], float(v))
        yield g
        g = GaugeMetricFamily("udip_alerts_24h", "Alertes émises sur 24 h", labels=["severity"])
        for sev, n in db.read_df("SELECT severity, count(*) FROM meta.alerts WHERE created_at > now() - "
                                 "interval '1 day' GROUP BY 1").itertuples(index=False, name=None):
            g.add_metric([sev], float(n))
        yield g


REGISTRY.register(PlatformCollectorDB())
