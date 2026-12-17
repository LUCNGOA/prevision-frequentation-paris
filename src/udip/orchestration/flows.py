"""Flows Prefect : planification, retries, journaux, reprise. Chaque flow est idempotent :
clé métier (`run_key`) + verrou PostgreSQL ; une exécution déjà réussie n'est pas rejouée."""
from __future__ import annotations

from typing import Any

from prefect import flow, get_run_logger, task
from prefect.cache_policies import NO_CACHE
from prefect.runtime import flow_run

from udip import db
from udip.orchestration.runlog import RunContext, pipeline_run
from udip.pipeline import (
    INGEST_ORDER,
    connectors,
    ingest_key,
    ingest_source,
    prepare_key,
    snapshot_fallback_if_needed,
    step_prepare,
    step_quality,
    train_key,
)


def _pf_id() -> str | None:
    try:
        return str(flow_run.id) if flow_run.id else None
    except Exception:
        return None


@task(retries=2, retry_delay_seconds=[30, 120], task_run_name="ingest-{source_id}", cache_policy=NO_CACHE)
def ingest_task(ctx: RunContext, source_id: str) -> list[dict[str, Any]]:
    from prefect.runtime import task_run
    attempt = int(getattr(task_run, "run_count", 1) or 1)
    with ctx.task(f"ingest:{source_id}", attempt=attempt) as t:
        res = ingest_source(source_id)
        t["rows"] = sum((b.get("n_records") or 0) for b in res)
        if any(b["status"] == "failed" for b in res):
            # on lève pour déclencher le retry Prefect ; au dernier essai l'échec est isolé (les autres sources continuent)
            raise RuntimeError(f"{source_id}: {res[0].get('error')}")
        return res


@flow(name="ingestion", log_prints=True)
def ingestion_flow(force: bool = False, trigger: str = "schedule") -> dict[str, Any]:
    logger = get_run_logger()
    with pipeline_run("ingestion", run_key=ingest_key(), trigger=trigger, force=force,
                      prefect_flow_run_id=_pf_id()) as ctx:
        if ctx.skipped:
            return {"skipped": True}
        results: dict[str, list[dict[str, Any]]] = {}
        available = connectors()
        for sid in INGEST_ORDER:
            if sid not in available:
                continue
            fut = ingest_task.submit(ctx, sid)
            try:
                results[sid] = fut.result()
            except Exception as exc:
                logger.error("source %s en échec définitif: %s", sid, exc)
                results[sid] = [{"status": "failed", "error": str(exc)}]
        snapshot_fallback_if_needed(results)
        ctx.summary = {sid: [b["status"] for b in r] for sid, r in results.items()}
        ctx.summary["quality"] = step_quality(ctx, ["sources"])
        failed = [s for s, r in results.items() if any(b["status"] == "failed" for b in r)]
        if failed:
            db.raise_alert("warning", "ingestion", f"{len(failed)} source(s) en échec : {', '.join(failed)}")
        return ctx.summary


@flow(name="preparation", log_prints=True)
def preparation_flow(force: bool = False, trigger: str = "schedule") -> dict[str, Any]:
    with pipeline_run("preparation", run_key=prepare_key(), trigger=trigger, force=force,
                      prefect_flow_run_id=_pf_id()) as ctx:
        if ctx.skipped:
            return {"skipped": True}
        ctx.summary = step_prepare(ctx)
        return ctx.summary


@flow(name="forecast", log_prints=True)
def forecast_flow(trigger: str = "schedule", force: bool = False) -> dict[str, Any]:
    from udip.ml.forecast import generate_forecasts
    from udip.ml.monitoring import run_monitoring
    with pipeline_run("forecast", trigger=trigger, prefect_flow_run_id=_pf_id()) as ctx:
        with ctx.task("generate_forecasts") as t:
            res = generate_forecasts(force=force)
            t["rows"], t["skipped"] = res.get("rows"), res["status"] == "skipped"
        with ctx.task("monitoring") as t:
            mon = run_monitoring()
            t["rows"] = len(mon)
        ctx.summary = {"forecast": res, "monitoring": [(m["subject"], m["status"]) for m in mon]}
        return ctx.summary


@flow(name="training", log_prints=True)
def training_flow(force: bool = False, trigger: str = "schedule") -> dict[str, Any]:
    from udip.ml.forecast import generate_forecasts
    from udip.ml.train import train
    no_model = not db.scalar("SELECT 1 FROM ml.model_versions WHERE status='production'")
    with pipeline_run("training", run_key=train_key(), trigger=trigger, force=force or no_model,
                      prefect_flow_run_id=_pf_id()) as ctx:
        if ctx.skipped:
            return {"skipped": True}
        with ctx.task("train_evaluate_register") as t:
            res = train(trigger=trigger)
            t["rows"] = len(res["summary"])
        with ctx.task("generate_forecasts") as t:
            fc = generate_forecasts()
            t["rows"] = fc.get("rows")
        ctx.summary = {"training": {k: res[k] for k in ("selected", "version", "promoted", "reason")},
                       "forecast": fc.get("status")}
        return ctx.summary


@flow(name="full-pipeline", log_prints=True)
def full_pipeline_flow(trigger: str = "manual", force: bool = False) -> dict[str, Any]:
    """Enchaîne ingestion → préparation → (entraînement si besoin) → prévision."""
    out = {"ingestion": ingestion_flow(force=force, trigger=trigger),
           "preparation": preparation_flow(force=force, trigger=trigger)}
    if force or not db.scalar("SELECT 1 FROM ml.model_versions WHERE status='production'"):
        out["training"] = training_flow(force=True, trigger=trigger)
    out["forecast"] = forecast_flow(trigger=trigger)
    return out
