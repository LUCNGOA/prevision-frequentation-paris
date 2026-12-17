"""Moteur d'ingestion : lots identifiés, stockage brut immuable, déduplication par empreinte,
historique dans meta.ingestion_history, puis traitement des lots en attente (reprise possible)."""
from __future__ import annotations

import hashlib
import json
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text

from udip import PROCESSING_VERSION, lake
from udip.connectors.base import Connector, FetchResult
from udip.db import get_engine
from udip.logging_utils import get_logger
from udip.sources import SOURCES

log = get_logger(__name__)
MAX_PROCESSING_ATTEMPTS = 3


@dataclass
class BatchSummary:
    source_id: str
    dataset: str
    batch_id: str
    status: str
    n_records: int | None = None
    error: str | None = None


def register_sources() -> None:
    """Charge/actualise le registre documenté des sources dans ref.data_sources (idempotent)."""
    import pandas as pd

    from udip.db import upsert
    df = pd.DataFrame([s.row() for s in SOURCES.values()])
    with get_engine().begin() as c:
        upsert(c, "ref.data_sources", df, keys=["source_id"])


def _sha256(payload: bytes | Path) -> str:
    h = hashlib.sha256()
    if isinstance(payload, Path):
        with payload.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    else:
        h.update(payload)
    return h.hexdigest()


def _size(payload: bytes | Path) -> int:
    return payload.stat().st_size if isinstance(payload, Path) else len(payload)


def store_batch(connector: Connector, fr: FetchResult) -> BatchSummary:
    """Enregistre un lot brut. Contenu identique au dernier lot réussi → `no_new_data` (pas de doublon)."""
    batch_id = str(uuid.uuid4())
    digest = _sha256(fr.payload)
    eng = get_engine()
    with eng.begin() as c:
        prev = c.execute(text(
            "SELECT batch_id FROM meta.ingestion_history WHERE source_id=:s AND dataset=:d AND content_hash=:h "
            "AND status='success' AND processing_status IN ('processed','pending') LIMIT 1"),
            {"s": connector.source_id, "d": fr.dataset, "h": digest}).scalar()
        status = "no_new_data" if (prev and fr.skip_if_unchanged) else "success"
        key = None
        if status == "success":
            key = lake.raw_key(connector.source_id, fr.dataset, batch_id, fr.ext, connector.domain)
            lake.put_raw(key, fr.payload, source_id=connector.source_id, batch_id=batch_id, content_hash=digest,
                         content_type=fr.content_type, extra_meta={"dataset": fr.dataset})
        c.execute(text(
            "INSERT INTO meta.ingestion_history(batch_id, source_id, dataset, status, raw_object_key, content_hash, "
            "bytes, n_records, params, finished_at, processing_status) VALUES (:b,:s,:d,:st,:k,:h,:by,:n,"
            "CAST(:p AS jsonb), now(), :ps)"),
            {"b": batch_id, "s": connector.source_id, "d": fr.dataset, "st": status, "k": key, "h": digest,
             "by": _size(fr.payload), "n": fr.n_records, "p": json.dumps(fr.params, default=str),
             "ps": "pending" if status == "success" else "not_applicable"})
    log.info("ingest source=%s dataset=%s batch=%s status=%s bytes=%d", connector.source_id, fr.dataset,
             batch_id, status, _size(fr.payload))
    return BatchSummary(connector.source_id, fr.dataset, batch_id, status, fr.n_records)


def record_failure(source_id: str, dataset: str, error: str, params: dict[str, Any] | None = None) -> BatchSummary:
    batch_id = str(uuid.uuid4())
    with get_engine().begin() as c:
        c.execute(text(
            "INSERT INTO meta.ingestion_history(batch_id, source_id, dataset, status, error, params, finished_at, "
            "processing_status) VALUES (:b,:s,:d,'failed',:e,CAST(:p AS jsonb),now(),'not_applicable')"),
            {"b": batch_id, "s": source_id, "d": dataset, "e": error[:2000], "p": json.dumps(params or {}, default=str)})
    log.error("ingest FAILED source=%s dataset=%s err=%s", source_id, dataset, error[:300])
    return BatchSummary(source_id, dataset, batch_id, "failed", error=error)


def ingest(connector: Connector) -> list[BatchSummary]:
    """Récupère et stocke les lots bruts d'une source. Un échec est enregistré, jamais masqué."""
    try:
        results = connector.fetch()
    except Exception as exc:
        return [record_failure(connector.source_id, "*", f"{type(exc).__name__}: {exc}")]
    out = []
    for fr in results:
        try:
            out.append(store_batch(connector, fr))
        finally:
            if isinstance(fr.payload, Path):
                fr.payload.unlink(missing_ok=True)
    return out


def process_pending(connectors: dict[str, Connector], source_ids: list[str] | None = None) -> list[BatchSummary]:
    """Traite les lots bruts en attente (ou en échec < 3 tentatives), dans l'ordre d'arrivée.

    Pour chaque lot : lecture raw/ → parse (contrat) → processed/ (Parquet) → upsert PostgreSQL, puis
    mise à jour du statut, le tout dans une transaction : un lot est entièrement chargé ou pas du tout.
    """
    sql = ("SELECT batch_id, source_id, dataset, raw_object_key, params FROM meta.ingestion_history "
           "WHERE status='success' AND (processing_status='pending' OR (processing_status='failed' "
           "AND processing_attempts < :m)) ORDER BY started_at")
    with get_engine().connect() as c:
        rows = c.execute(text(sql), {"m": MAX_PROCESSING_ATTEMPTS}).mappings().all()
    out = []
    for r in rows:
        if source_ids and r["source_id"] not in source_ids:
            continue
        conn_obj = connectors.get(r["source_id"])
        if conn_obj is None:
            continue
        bid = str(r["batch_id"])
        try:
            ext = Path(r["raw_object_key"]).suffix
            with tempfile.TemporaryDirectory() as tmp:
                local = lake.download("raw", r["raw_object_key"], Path(tmp) / f"raw{ext}")
                raw: bytes | Path = local if ext == ".zip" else local.read_bytes()
                tables = conn_obj.parse(raw, r["dataset"], dict(r["params"] or {}))
            for name, df in tables.items():
                if len(df):
                    key = f"{conn_obj.domain}/{r['source_id']}/{name}/batch={bid}.parquet"
                    lake.put_parquet("processed", key, df, source_id=r["source_id"], batch_id=bid)
            with get_engine().begin() as c:
                n = conn_obj.load(c, tables, bid)
                c.execute(text("UPDATE meta.ingestion_history SET processing_status='processed', processed_at=now(), "
                               "processing_version=:v, n_loaded=:n, processing_error=NULL, "
                               "processing_attempts=processing_attempts+1 WHERE batch_id=:b"),
                          {"v": PROCESSING_VERSION, "n": n, "b": bid})
            log.info("process source=%s dataset=%s batch=%s rows=%d", r["source_id"], r["dataset"], bid, n)
            out.append(BatchSummary(r["source_id"], r["dataset"], bid, "processed", n))
        except Exception as exc:
            with get_engine().begin() as c:
                c.execute(text("UPDATE meta.ingestion_history SET processing_status='failed', processing_error=:e, "
                               "processing_attempts=processing_attempts+1 WHERE batch_id=:b"),
                          {"e": f"{type(exc).__name__}: {exc}"[:2000], "b": bid})
            log.exception("process FAILED source=%s batch=%s", r["source_id"], bid)
            out.append(BatchSummary(r["source_id"], r["dataset"], bid, "failed", error=str(exc)))
    return out
