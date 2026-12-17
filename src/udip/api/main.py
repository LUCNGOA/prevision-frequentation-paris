"""API REST de la plateforme (FastAPI). Documentation interactive : /docs (Swagger) et /redoc."""
from __future__ import annotations

import math
import time
from datetime import date
from typing import Annotated, Any

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

from udip import __version__, repository
from udip.config import get_settings
from udip.logging_utils import get_logger
from udip.metrics_exporter import REGISTRY

log = get_logger("udip.api")
app = FastAPI(
    title="Urban Data Intelligence Platform API",
    version=__version__,
    description=(
        "Prévision à 7 jours de la fréquentation de sites urbains parisiens (comptages vélo Paris Open Data "
        "utilisés comme **substitut** de fréquentation : ni piétons, ni audience publicitaire). "
        "Toutes les réponses proviennent de PostgreSQL ; les données synthétiques sont signalées par `is_synthetic`."
    ),
)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:8501"], allow_methods=["GET", "POST"],
                   allow_headers=["*"])
REQS = Counter("udip_api_requests_total", "Requêtes API", ["method", "route", "status"], registry=REGISTRY)
LAT = Histogram("udip_api_request_seconds", "Latence API", ["route"], registry=REGISTRY)
SITE_ID = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,40}$", description="identifiant du site")]


@app.middleware("http")
async def observe(request: Request, call_next: Any) -> Response:
    t0 = time.perf_counter()
    route = request.scope.get("route")
    try:
        response: Response = await call_next(request)
    except Exception:
        log.exception("erreur non gérée %s %s", request.method, request.url.path)
        REQS.labels(request.method, "unhandled", "500").inc()
        raise
    path = getattr(request.scope.get("route"), "path", route or request.url.path)
    REQS.labels(request.method, str(path), str(response.status_code)).inc()
    LAT.labels(str(path)).observe(time.perf_counter() - t0)
    return response


def records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """DataFrame → JSON (NaN → null, dates ISO)."""
    out = []
    for r in df.to_dict(orient="records"):
        out.append({k: (None if isinstance(v, float) and math.isnan(v) else
                        v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()})
    return out


def require_api_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
    key = get_settings().api_key
    if not key or key == "change-me":
        raise HTTPException(503, "API_KEY non configurée : endpoints d'écriture désactivés")
    if x_api_key != key:
        raise HTTPException(401, "clé API invalide")


class Health(BaseModel):
    status: str = Field(description="ok | degraded")
    version: str
    services: list[dict[str, Any]]


@app.get("/health", response_model=Health, tags=["système"])
def health() -> Health:
    """Vérifie PostgreSQL (obligatoire) et rapporte l'état des autres services."""
    services = repository.service_health()
    pg = next(s for s in services if s["service"] == "postgres")
    if pg["status"] != "up":
        raise HTTPException(503, "PostgreSQL indisponible")
    core_down = [s for s in services if s["status"] == "down"]
    return Health(status="degraded" if core_down else "ok", version=__version__, services=services)


@app.get("/sites", tags=["référentiel"])
def list_sites(eligible_only: bool = Query(False, description="seulement les sites modélisés")) -> list[dict[str, Any]]:
    return records(repository.sites(eligible_only))


@app.get("/sites/{site_id}", tags=["référentiel"])
def get_site(site_id: SITE_ID) -> dict[str, Any]:
    s = repository.site(site_id)
    if s is None:
        raise HTTPException(404, f"site {site_id} inconnu")
    return records(pd.DataFrame([{k: v for k, v in s.items() if k != "counters"}]))[0] | {"counters": records(
        pd.DataFrame(s["counters"]))}


@app.get("/historical-data", tags=["données"])
def historical_data(site_id: str | None = Query(None, pattern=r"^[A-Za-z0-9_-]{1,40}$"),
                    start: date | None = None, end: date | None = None,
                    limit: int = Query(5000, ge=1, le=50000)) -> dict[str, Any]:
    if start and end and start > end:
        raise HTTPException(422, "start doit être antérieur à end")
    df = repository.historical(site_id, start, end, limit)
    return {"count": len(df), "data": records(df)}


@app.get("/forecasts", tags=["prévisions"])
def get_forecasts(site_id: str | None = Query(None, pattern=r"^[A-Za-z0-9_-]{1,40}$"),
                  origin: date | None = Query(None, description="date d'origine (défaut : la plus récente)")
                  ) -> dict[str, Any]:
    df = repository.forecasts(site_id, origin)
    if df.empty:
        raise HTTPException(404, "aucune prévision disponible (pipeline pas encore exécuté ?)")
    return {"model_version": df["model_version"].iloc[0], "origin_day": str(df["origin_day"].iloc[0]),
            "interval": "intervalle empirique 80 % (quantiles 10-90 % des erreurs de backtest)",
            "count": len(df), "data": records(df)}


@app.get("/model-performance", tags=["modèles"])
def model_performance(scope: str = Query("global", pattern="^(global|fold|site|day_type|month)$")) -> dict[str, Any]:
    versions = repository.model_versions()
    metrics = repository.backtest_metrics(scope=scope)
    return {"versions": records(versions), "backtest_scope": scope, "backtest": records(metrics),
            "metric_definitions": {"wape": "Σ|prévu-réel| / Σ réel (%)", "bias_pct": "Σ(prévu-réel) / Σ réel (%)",
                                   "mae": "erreur absolue moyenne (passages/jour)", "rmse": "racine de l'erreur "
                                   "quadratique moyenne"}}


@app.get("/data-quality", tags=["qualité"])
def data_quality(history: bool = False) -> dict[str, Any]:
    df = repository.data_quality(latest_only=not history)
    counts = df["status"].value_counts().to_dict() if len(df) else {}
    return {"summary": counts, "checks": records(df)}


@app.get("/pipeline-status", tags=["orchestration"])
def pipeline_status(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    return {"runs": records(repository.pipeline_runs(limit)), "sources": records(repository.source_status()),
            "scheduled": records(repository.prefect_schedule()), "alerts": records(repository.alerts(20))}


@app.get("/overview", tags=["système"])
def overview() -> dict[str, Any]:
    return records(pd.DataFrame([repository.overview()]))[0]


FLOWS = {"ingestion": "ingestion/daily-ingestion", "preparation": "preparation/daily-preparation",
         "forecast": "forecast/daily-forecast", "training": "training/weekly-training",
         "full": "full-pipeline/manual-full-pipeline"}


@app.post("/pipeline/run/{flow}", tags=["orchestration"], dependencies=[Depends(require_api_key)], status_code=202)
def trigger_flow(flow: str = Path(pattern="^(ingestion|preparation|forecast|training|full)$")) -> dict[str, Any]:
    """Déclenche un déploiement Prefect (exécution asynchrone par le worker). Protégé par en-tête `X-API-Key`."""
    from prefect.deployments import run_deployment
    try:
        fr = run_deployment(name=FLOWS[flow], timeout=0, parameters={"trigger": "api"})
    except Exception as exc:
        raise HTTPException(503, f"Prefect indisponible : {exc}") from exc
    return {"flow": flow, "flow_run_id": str(fr.id), "state": fr.state_name}


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
