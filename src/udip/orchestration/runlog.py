"""Journal d'exécution (meta.pipeline_runs / meta.task_runs) : historique, durées, tentatives,
idempotence par clé métier et verrou anti-concurrence. Indépendant de Prefect : l'historique reste
consultable même si le serveur Prefect est arrêté."""
from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text

from udip import db
from udip.logging_utils import get_logger

log = get_logger(__name__)


class AlreadyRunningError(RuntimeError):
    pass


@dataclass
class RunContext:
    run_id: str
    flow_name: str
    skipped: bool = False
    summary: dict[str, Any] = field(default_factory=dict)

    @contextmanager
    def task(self, name: str, attempt: int = 1) -> Iterator[dict[str, Any]]:
        info: dict[str, Any] = {}
        with db.get_engine().begin() as c:
            tid = c.execute(text("INSERT INTO meta.task_runs(run_id, task_name, status, attempts) "
                                 "VALUES (:r,:t,'running',:a) RETURNING task_run_id"),
                            {"r": self.run_id, "t": name, "a": attempt}).scalar()
        t0 = time.monotonic()
        try:
            yield info
        except Exception as exc:
            with db.get_engine().begin() as c:
                c.execute(text("UPDATE meta.task_runs SET status='failed', finished_at=now(), error=:e "
                               "WHERE task_run_id=:i"), {"e": f"{type(exc).__name__}: {exc}"[:2000], "i": tid})
            log.error("task FAILED flow=%s task=%s attempt=%d after %.1fs: %s", self.flow_name, name, attempt,
                      time.monotonic() - t0, exc)
            raise
        status = "skipped" if info.get("skipped") else "success"
        with db.get_engine().begin() as c:
            c.execute(text("UPDATE meta.task_runs SET status=:s, finished_at=now(), rows=:n WHERE task_run_id=:i"),
                      {"s": status, "n": info.get("rows"), "i": tid})
        log.info("task %s flow=%s task=%s %.1fs", status, self.flow_name, name, time.monotonic() - t0)


def _json(obj: Any) -> str:
    """Sérialise un résumé d'exécution (clés non-texte, dates, numpy) sans jamais échouer."""
    def norm(o: Any) -> Any:
        if isinstance(o, dict):
            return {str(k): norm(v) for k, v in o.items()}
        if isinstance(o, list | tuple):
            return [norm(v) for v in o]
        return o
    return json.dumps(norm(obj), default=str)


def already_succeeded(run_key: str) -> bool:
    return bool(db.scalar("SELECT 1 FROM meta.pipeline_runs WHERE run_key=:k AND status='success'", {"k": run_key}))


@contextmanager
def pipeline_run(flow_name: str, *, run_key: str | None = None, trigger: str = "manual",
                 params: dict[str, Any] | None = None, prefect_flow_run_id: str | None = None,
                 force: bool = False) -> Iterator[RunContext]:
    """Ouvre une exécution. Si `run_key` a déjà réussi (et pas `force`), l'exécution est marquée `skipped`."""
    run_id = str(uuid.uuid4())
    with db.advisory_lock(f"flow:{flow_name}") as got:
        if not got:
            raise AlreadyRunningError(f"{flow_name} déjà en cours d'exécution")
        skip = bool(run_key and not force and already_succeeded(run_key))
        if force and run_key and already_succeeded(run_key):
            run_key = f"{run_key}:force:{run_id[:8]}"  # relance explicite : tracée sans violer l'unicité
        with db.get_engine().begin() as c:
            c.execute(text("""INSERT INTO meta.pipeline_runs(run_id, flow_name, run_key, trigger, status, params,
                                                            prefect_flow_run_id)
                              VALUES (:r,:f,:k,:t,:s,CAST(:p AS jsonb),:pf)"""),
                      {"r": run_id, "f": flow_name, "k": None if skip else run_key, "t": trigger,
                       "s": "skipped" if skip else "running", "p": json.dumps(params or {}, default=str),
                       "pf": prefect_flow_run_id})
        ctx = RunContext(run_id, flow_name, skipped=skip)
        if skip:
            with db.get_engine().begin() as c:
                c.execute(text("UPDATE meta.pipeline_runs SET finished_at=now(), summary=CAST(:s AS jsonb) "
                               "WHERE run_id=:r"),
                          {"s": json.dumps({"reason": f"déjà exécuté ({run_key})"}), "r": run_id})
            log.info("flow %s skipped (run_key=%s déjà réussi)", flow_name, run_key)
            yield ctx
            return
        try:
            yield ctx
        except Exception as exc:
            with db.get_engine().begin() as c:
                c.execute(text("UPDATE meta.pipeline_runs SET status='failed', finished_at=now(), error=:e, "
                               "summary=CAST(:s AS jsonb) WHERE run_id=:r"),
                          {"e": f"{type(exc).__name__}: {exc}"[:2000], "r": run_id,
                           "s": _json(ctx.summary)})
            db.raise_alert("critical", f"pipeline:{flow_name}", f"Échec du flow {flow_name}: {exc}"[:500],
                           {"run_id": run_id})
            raise
        with db.get_engine().begin() as c:
            c.execute(text("UPDATE meta.pipeline_runs SET status='success', finished_at=now(), "
                           "summary=CAST(:s AS jsonb) WHERE run_id=:r"),
                      {"s": _json(ctx.summary), "r": run_id})
