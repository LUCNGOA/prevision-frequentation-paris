"""Data Lake MinIO : zones raw / processed / curated (+ models, mlflow, dvc).

Règles :
* les objets `raw/` sont immuables : chemin unique par lot (`<source>/<dataset>/ingest_date=YYYY-MM-DD/<batch_id>.<ext>`),
  jamais réécrits — `put_raw` refuse d'écraser un objet existant ;
* chaque objet porte ses métadonnées de provenance (source, lot, date d'ingestion, version de traitement, empreinte).
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import pandas as pd
from minio import Minio
from minio.error import S3Error

from udip import PROCESSING_VERSION
from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger(__name__)
BUCKETS = ("raw", "processed", "curated", "models", "mlflow", "dvc")
DOMAINS = ("mobility", "weather", "calendar", "events", "geography")


@dataclass(frozen=True)
class ObjectRef:
    bucket: str
    key: str

    @property
    def uri(self) -> str:
        return f"s3://{self.bucket}/{self.key}"


@lru_cache
def client() -> Minio:
    s = get_settings()
    return Minio(s.minio_endpoint, access_key=s.minio_root_user, secret_key=s.minio_root_password, secure=s.minio_secure)


def ensure_buckets() -> list[str]:
    """Crée les buckets manquants (idempotent) et dépose un marqueur par domaine pour rendre l'arborescence visible."""
    created = []
    c = client()
    for b in BUCKETS:
        if not c.bucket_exists(b):
            c.make_bucket(b)
            created.append(b)
    for zone in ("raw", "processed"):
        for d in DOMAINS:
            key = f"{d}/_README.txt"
            if not exists(zone, key):
                c.put_object(zone, key, io.BytesIO(_readme(zone, d)), len(_readme(zone, d)), content_type="text/plain")
    if not exists("curated", "daily_site_data/_README.txt"):
        body = b"Jeu analytique site x jour (features + cible), versionne par date de construction.\n"
        c.put_object("curated", "daily_site_data/_README.txt", io.BytesIO(body), len(body), content_type="text/plain")
    return created


def _readme(zone: str, domain: str) -> bytes:
    txt = {"raw": "Donnees brutes, format d'origine, immuables (un objet par lot d'ingestion).",
           "processed": "Donnees nettoyees et harmonisees (Parquet), reproductibles depuis raw/."}[zone]
    return f"{zone}/{domain}: {txt}\n".encode()


def exists(bucket: str, key: str) -> bool:
    try:
        client().stat_object(bucket, key)
        return True
    except S3Error as exc:
        if exc.code in ("NoSuchKey", "NoSuchObject", "NoSuchBucket"):
            return False
        raise


def _meta(source_id: str, batch_id: str, content_hash: str | None, extra: dict[str, str] | None) -> dict[str, str]:
    m = {"source": source_id, "batch-id": batch_id, "ingested-at": datetime.now(UTC).isoformat(),
         "processing-version": PROCESSING_VERSION}
    if content_hash:
        m["content-sha256"] = content_hash
    m.update({k: str(v) for k, v in (extra or {}).items()})
    return m


def raw_key(source_id: str, dataset: str, batch_id: str, ext: str, domain: str) -> str:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    return f"{domain}/{source_id}/{dataset}/ingest_date={day}/{batch_id}.{ext}"


def put_raw(key: str, data: bytes | Path, *, source_id: str, batch_id: str, content_hash: str,
            content_type: str, extra_meta: dict[str, str] | None = None) -> ObjectRef:
    """Dépose un objet brut. Refuse d'écraser (immutabilité de la zone raw)."""
    if exists("raw", key):
        raise FileExistsError(f"s3://raw/{key} existe déjà : la zone raw est immuable")
    meta = _meta(source_id, batch_id, content_hash, extra_meta)
    if isinstance(data, Path):
        client().fput_object("raw", key, str(data), content_type=content_type, metadata=meta)
    else:
        client().put_object("raw", key, io.BytesIO(data), len(data), content_type=content_type, metadata=meta)
    log.info("lake put raw key=%s", key)
    return ObjectRef("raw", key)


def get_bytes(bucket: str, key: str) -> bytes:
    r = client().get_object(bucket, key)
    try:
        return r.read()
    finally:
        r.close()
        r.release_conn()


def download(bucket: str, key: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    client().fget_object(bucket, key, str(dest))
    return dest


def put_parquet(bucket: str, key: str, df: pd.DataFrame, *, source_id: str, batch_id: str,
                extra_meta: dict[str, str] | None = None) -> ObjectRef:
    """Écrit un DataFrame en Parquet (zones processed / curated ; ré-écriture autorisée car reproductible)."""
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    data = buf.getvalue()
    client().put_object(bucket, key, io.BytesIO(data), len(data), content_type="application/vnd.apache.parquet",
                        metadata=_meta(source_id, batch_id, None, {"rows": str(len(df)), **(extra_meta or {})}))
    return ObjectRef(bucket, key)


def read_parquet(bucket: str, key: str) -> pd.DataFrame:
    return pd.read_parquet(io.BytesIO(get_bytes(bucket, key)))


def put_file(bucket: str, key: str, path: Path, content_type: str = "application/octet-stream") -> ObjectRef:
    client().fput_object(bucket, key, str(path), content_type=content_type)
    return ObjectRef(bucket, key)


def zone_summary() -> pd.DataFrame:
    """Nombre d'objets et volume par bucket / domaine (pour le dashboard)."""
    rows = []
    c = client()
    for b in ("raw", "processed", "curated", "models"):
        if not c.bucket_exists(b):
            continue
        agg: dict[str, list[float]] = {}
        for o in c.list_objects(b, recursive=True):
            if o.object_name.endswith("_README.txt"):
                continue
            dom = o.object_name.split("/", 1)[0]
            a = agg.setdefault(dom, [0, 0, 0.0])
            a[0] += 1
            a[1] += o.size or 0
            ts = o.last_modified.timestamp() if o.last_modified else 0.0
            a[2] = max(a[2], ts)
        for dom, (n, size, ts) in agg.items():
            rows.append({"zone": b, "domain": dom, "objects": int(n), "bytes": int(size),
                         "last_modified": datetime.fromtimestamp(ts, UTC) if ts else None})
    return pd.DataFrame(rows, columns=["zone", "domain", "objects", "bytes", "last_modified"])
