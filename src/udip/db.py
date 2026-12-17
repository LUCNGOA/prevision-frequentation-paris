"""Accès PostgreSQL : moteur, migrations versionnées, upserts transactionnels, verrous, checkpoints."""
from __future__ import annotations

import hashlib
import json
import time
import zlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from psycopg2.extras import execute_values
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger(__name__)
MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


@lru_cache
def get_engine() -> Engine:
    s = get_settings()
    return create_engine(s.database_url, pool_pre_ping=True, pool_size=3, max_overflow=2, future=True)


def wait_for_db(timeout: float = 90.0) -> None:
    """Attend que PostgreSQL accepte les connexions (utile au démarrage des conteneurs)."""
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with get_engine().connect() as c:
                c.execute(text("SELECT 1"))
            return
        except Exception as exc:
            last = exc
            time.sleep(2)
    raise RuntimeError(f"PostgreSQL injoignable après {timeout}s: {last}")


# ------------------------------------------------------------------ migrations
def migrate(engine: Engine | None = None) -> list[str]:
    """Applique, dans l'ordre et une seule fois, les fichiers migrations/NNN_*.sql.

    Chaque migration s'exécute dans sa propre transaction ; la somme de contrôle est
    enregistrée pour détecter une modification a posteriori d'une migration déjà appliquée.
    """
    engine = engine or get_engine()
    applied: list[str] = []
    with engine.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(424242)"))  # évite deux migrations concurrentes
        c.execute(text("CREATE SCHEMA IF NOT EXISTS meta"))
        c.execute(text(
            "CREATE TABLE IF NOT EXISTS meta.schema_migrations (version text PRIMARY KEY, "
            "checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"))
        done = dict(c.execute(text("SELECT version, checksum FROM meta.schema_migrations")).all())
        for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
            sql = f.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if f.stem in done:
                if done[f.stem] != checksum:
                    raise RuntimeError(f"Migration {f.name} modifiée après application : créer une nouvelle migration.")
                continue
            log.info("migration apply=%s", f.name)
            c.exec_driver_sql(sql)
            c.execute(text("INSERT INTO meta.schema_migrations(version, checksum) VALUES (:v, :c)"),
                      {"v": f.stem, "c": checksum})
            applied.append(f.stem)
    return applied


# ------------------------------------------------------------------ écriture
def _py(v: Any) -> Any:
    """Convertit les scalaires numpy/pandas en types Python acceptés par psycopg2."""
    if v is None:
        return None
    if isinstance(v, float) and np.isnan(v):
        return None
    if v is pd.NaT:
        return None
    if isinstance(v, np.generic):
        v = v.item()
        return None if isinstance(v, float) and np.isnan(v) else v
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if isinstance(v, dict | list):
        return json.dumps(v, default=str)
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def upsert(conn: Connection, table: str, df: pd.DataFrame, keys: Sequence[str],
           update_cols: Sequence[str] | None = None, page_size: int = 5000, where: str | None = None) -> int:
    """INSERT ... ON CONFLICT (keys) DO UPDATE — idempotent, dans la transaction de `conn`.

    `where` (optionnel) restreint la mise à jour, ex. ne pas écraser une donnée consolidée.
    """
    if df.empty:
        return 0
    cols = list(df.columns)
    update_cols = [c for c in (update_cols if update_cols is not None else cols) if c not in keys]
    conflict = ", ".join(keys)
    action = ("DO UPDATE SET " + ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)) if update_cols else "DO NOTHING"
    if where and update_cols:
        action += f" WHERE {where}"
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES %s ON CONFLICT ({conflict}) {action}"
    rows = [tuple(_py(v) for v in r) for r in df.itertuples(index=False, name=None)]
    raw = conn.connection.dbapi_connection  # connexion psycopg2 sous-jacente, même transaction
    with raw.cursor() as cur:
        execute_values(cur, sql, rows, page_size=page_size)
    return len(rows)


def read_df(sql: str, params: dict[str, Any] | None = None, conn: Connection | None = None) -> pd.DataFrame:
    if conn is not None:
        return pd.read_sql_query(text(sql), conn, params=params)
    with get_engine().connect() as c:
        return pd.read_sql_query(text(sql), c, params=params)


def scalar(sql: str, params: dict[str, Any] | None = None) -> Any:
    with get_engine().connect() as c:
        return c.execute(text(sql), params or {}).scalar()


# ------------------------------------------------------------------ verrous & checkpoints
@contextmanager
def advisory_lock(name: str) -> Iterator[bool]:
    """Verrou applicatif PostgreSQL non bloquant : `yield True` si obtenu, `False` si déjà pris.

    Empêche deux exécutions simultanées d'un même flow (planificateur + rattrapage + bootstrap).
    """
    key = zlib.crc32(name.encode()) & 0x7FFFFFFF
    conn = get_engine().connect()
    got = False
    try:
        got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar())
        conn.commit()
        yield got
    finally:
        try:
            if got:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                conn.commit()
        finally:
            conn.close()


def get_checkpoint(name: str, default: Any = None) -> Any:
    v = scalar("SELECT value FROM meta.checkpoints WHERE name = :n", {"n": name})
    return default if v is None else v


def set_checkpoint(name: str, value: Any, conn: Connection | None = None) -> None:
    sql = text("INSERT INTO meta.checkpoints(name, value, updated_at) VALUES (:n, CAST(:v AS jsonb), now()) "
               "ON CONFLICT (name) DO UPDATE SET value = EXCLUDED.value, updated_at = now()")
    params = {"n": name, "v": json.dumps(value, default=str)}
    if conn is not None:
        conn.execute(sql, params)
    else:
        with get_engine().begin() as c:
            c.execute(sql, params)


def raise_alert(severity: str, source: str, message: str, details: dict[str, Any] | None = None) -> None:
    """Enregistre une alerte (table meta.alerts) et la pousse vers ALERT_WEBHOOK_URL si configurée."""
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO meta.alerts(severity, source, message, details) "
                       "VALUES (:s, :src, :m, CAST(:d AS jsonb))"),
                  {"s": severity, "src": source, "m": message, "d": json.dumps(details or {}, default=str)})
    log.warning("ALERT severity=%s source=%s message=%s", severity, source, message)
    url = get_settings().alert_webhook_url
    if url:
        import requests
        try:
            requests.post(url, json={"severity": severity, "source": source, "message": message,
                                     "details": details or {}}, timeout=10)
        except requests.RequestException as exc:
            log.error("webhook d'alerte en échec: %s", exc)
