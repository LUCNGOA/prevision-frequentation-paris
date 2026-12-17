"""Point d'entrée du conteneur `worker` : initialisation, rattrapage après redémarrage, puis service
des déploiements Prefect planifiés (horaires configurables, fuseau Europe/Paris)."""
from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from prefect import serve
from prefect.schedules import Cron
from prometheus_client import start_http_server

from udip import db
from udip.cli import bootstrap_infra
from udip.config import get_settings
from udip.logging_utils import get_logger
from udip.orchestration.flows import forecast_flow, full_pipeline_flow, ingestion_flow, preparation_flow, training_flow
from udip.orchestration.runlog import AlreadyRunningError

log = get_logger("udip.worker")


def _due(cron: str, now: datetime) -> bool:
    """Vrai si l'horaire quotidien `M H * * *` (ou hebdo `M H * * D`) d'aujourd'hui est déjà passé."""
    m, h, _, _, dow = cron.split()[:5]
    if dow != "*" and now.isoweekday() % 7 != int(dow) % 7:
        return False
    return (now.hour, now.minute) >= (int(h), int(m))


def catch_up() -> None:
    """Rattrapage : exécute les flows du jour dont l'horaire est passé et qui n'ont pas réussi
    (ex. machine éteinte à 6 h). Les clés métier évitent toute double exécution."""
    s = get_settings()
    now = datetime.now(ZoneInfo(s.timezone))
    no_model = not db.scalar("SELECT 1 FROM ml.model_versions WHERE status='production'")
    plan = [(s.schedule_ingest, ingestion_flow), (s.schedule_prepare, preparation_flow)]
    try:
        for cron, fl in plan:
            if _due(cron, now) or no_model:
                fl(trigger="catchup")
        if no_model:
            training_flow(trigger="catchup")
        if _due(s.schedule_forecast, now) or no_model:
            forecast_flow(trigger="catchup")
    except AlreadyRunningError as exc:
        log.info("rattrapage ignoré : %s", exc)
    except Exception:
        log.exception("rattrapage en échec ; les exécutions planifiées reprendront normalement")


def main() -> None:
    s = get_settings()
    bootstrap_infra()
    start_http_server(int(os.getenv("WORKER_METRICS_PORT", "9101")))
    if os.getenv("UDIP_SKIP_CATCHUP", "0") != "1":
        catch_up()
    tz = s.timezone
    log.info("serving deployments ingest=%s prepare=%s forecast=%s train=%s tz=%s", s.schedule_ingest,
             s.schedule_prepare, s.schedule_forecast, s.schedule_train, tz)
    serve(
        ingestion_flow.to_deployment(name="daily-ingestion", schedule=Cron(s.schedule_ingest, timezone=tz),
                                     tags=["udip", "ingestion"]),
        preparation_flow.to_deployment(name="daily-preparation", schedule=Cron(s.schedule_prepare, timezone=tz),
                                       tags=["udip", "preparation"]),
        forecast_flow.to_deployment(name="daily-forecast", schedule=Cron(s.schedule_forecast, timezone=tz),
                                    tags=["udip", "forecast"]),
        training_flow.to_deployment(name="weekly-training", schedule=Cron(s.schedule_train, timezone=tz),
                                    tags=["udip", "training"]),
        full_pipeline_flow.to_deployment(name="manual-full-pipeline", tags=["udip", "manual"]),
        limit=1,
    )


if __name__ == "__main__":
    main()
