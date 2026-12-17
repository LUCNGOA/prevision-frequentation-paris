"""Interface en ligne de commande : `python -m udip.cli <commande>` (ou `udip <commande>` dans le conteneur)."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from sqlalchemy import text

from udip import db, lake
from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger("udip.cli")


def ensure_databases() -> None:
    """Crée les bases annexes (mlflow, prefect) si absentes — utile si le volume Postgres préexiste."""
    eng = db.get_engine()
    with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        for name in ("mlflow", "prefect"):
            if not c.execute(text("SELECT 1 FROM pg_database WHERE datname=:n"), {"n": name}).scalar():
                c.execute(text(f'CREATE DATABASE "{name}"'))
                log.info("database created: %s", name)


def bootstrap_infra() -> dict[str, Any]:
    from udip.ingestion import register_sources
    db.wait_for_db()
    applied = db.migrate()
    ensure_databases()
    created = lake.ensure_buckets()
    register_sources()
    log.info("infra ready migrations=%s buckets_created=%s", applied, created)
    return {"migrations_applied": applied, "buckets_created": created}


def status() -> dict[str, Any]:
    q = {
        "sites": "SELECT count(*) FROM ref.sites",
        "eligible_sites": "SELECT count(*) FROM ref.sites WHERE is_eligible",
        "counter_daily_rows": "SELECT count(*) FROM ops.counter_daily",
        "daily_footfall_rows": "SELECT count(*) FROM ops.daily_footfall",
        "first_day": "SELECT min(day)::text FROM ops.daily_footfall",
        "last_day": "SELECT max(day)::text FROM ops.daily_footfall",
        "weather_rows": "SELECT count(*) FROM ops.weather",
        "events": "SELECT count(*) FROM ops.events",
        "feature_rows": "SELECT count(*) FROM analytics.site_day_features",
        "production_model": "SELECT model_version FROM ml.model_versions WHERE status='production'",
        "forecast_rows": "SELECT count(*) FROM ml.forecasts",
        "last_forecast_origin": "SELECT max(origin_day)::text FROM ml.forecasts",
        "ingestion_batches": "SELECT count(*) FROM meta.ingestion_history",
        "pipeline_runs": "SELECT count(*) FROM meta.pipeline_runs",
        "synthetic_rows": "SELECT count(*) FROM ops.daily_footfall WHERE is_synthetic",
        "duplicate_site_days": "SELECT count(*) FROM (SELECT site_id, day FROM ops.daily_footfall "
                               "GROUP BY 1,2 HAVING count(*)>1) x",
    }
    return {k: db.scalar(v) for k, v in q.items()}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="udip", description="Urban Data Intelligence Platform")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="applique les migrations SQL")
    sub.add_parser("init", help="migrations + buckets MinIO + registre des sources")
    b = sub.add_parser("bootstrap", help="init + pipeline complet si nécessaire (idempotent)")
    b.add_argument("--force", action="store_true")
    for name in ("ingest", "prepare", "train", "forecast"):
        sp = sub.add_parser(name)
        sp.add_argument("--force", action="store_true")
    sub.add_parser("quality", help="exécute tous les contrôles qualité")
    sub.add_parser("monitor", help="dérive des données + performance réalisée")
    sub.add_parser("status", help="volumes et état (JSON)")
    e = sub.add_parser("export", help="exporte le jeu curated en Parquet (pour DVC)")
    e.add_argument("--out", default="data/exports/site_day_features.parquet")
    a = sub.add_parser("offline-backtest", help="backtest hors ligne depuis un export Parquet (DVC repro)")
    a.add_argument("--data", default="data/exports/site_day_features.parquet")
    a.add_argument("--out", default="reports/metrics.json")
    args = p.parse_args(argv)

    if args.cmd == "migrate":
        db.wait_for_db()
        print(json.dumps({"applied": db.migrate()}))
    elif args.cmd == "init":
        print(json.dumps(bootstrap_infra()))
    elif args.cmd == "bootstrap":
        bootstrap_infra()
        from udip.orchestration.flows import full_pipeline_flow
        res = full_pipeline_flow(trigger="bootstrap", force=args.force)
        print(json.dumps(res, default=str, ensure_ascii=False)[:4000])
        print(json.dumps(status(), default=str))
    elif args.cmd in ("ingest", "prepare", "train", "forecast"):
        from udip.orchestration import flows
        fl = {"ingest": flows.ingestion_flow, "prepare": flows.preparation_flow, "train": flows.training_flow,
              "forecast": flows.forecast_flow}[args.cmd]
        from udip.orchestration.runlog import _json
        print(_json(fl(trigger="manual", force=args.force))[:4000])
    elif args.cmd == "quality":
        from udip.quality import run_checks
        res = run_checks()
        print(json.dumps([r.__dict__ for r in res], default=str, ensure_ascii=False, indent=1))
    elif args.cmd == "monitor":
        from udip.ml.monitoring import run_monitoring
        print(json.dumps(run_monitoring(), default=str, ensure_ascii=False, indent=1))
    elif args.cmd == "status":
        print(json.dumps(status(), default=str, indent=1))
    elif args.cmd == "export":
        from pathlib import Path
        df = db.read_df("SELECT * FROM analytics.site_day_features ORDER BY site_id, day")
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        df.drop(columns=["built_at"]).to_parquet(args.out, index=False)
        print(json.dumps({"rows": len(df), "out": args.out}))
    elif args.cmd == "offline-backtest":
        from udip.ml.offline import offline_backtest
        print(json.dumps(offline_backtest(args.data, args.out), default=str, indent=1))
    _ = get_settings()
    return 0


if __name__ == "__main__":
    sys.exit(main())
