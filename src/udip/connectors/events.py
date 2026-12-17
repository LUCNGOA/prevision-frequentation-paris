"""SOURCE 4 — Événements « Que faire à Paris ? ».

Le jeu ne publie que les événements en cours ou à venir : l'historique se constitue par accumulation
quotidienne (upsert par identifiant, `first_seen_at` conservé). Les événements sans coordonnées valides
(0,0 ou hors Paris) sont écartés de la jointure géographique mais comptés par le contrôle qualité.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy.engine import Connection

from udip import db
from udip.connectors.base import Connector, FetchResult
from udip.contracts import EVENTS
from udip.sources import PARIS_ODS

URL = f"{PARIS_ODS}/que-faire-a-paris-/exports/json"
FIELDS = "id,title,date_start,date_end,lat_lon,qfap_tags,address_zipcode,price_type"


class EventsConnector(Connector):
    source_id = "paris_events"
    domain = "events"

    def fetch(self) -> list[FetchResult]:
        r = self.http.get(URL, params={"select": FIELDS}, expect="json", min_bytes=20)
        return [FetchResult("events", r.content, "json", "application/json", {"select": FIELDS}, len(r.json()))]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        df = pd.DataFrame(json.loads(raw if isinstance(raw, bytes) else raw.read_bytes()))
        if df.empty:
            return {"events": pd.DataFrame(columns=EVENTS.column_names)}
        ll = df["lat_lon"].apply(lambda v: v if isinstance(v, dict) else {})
        lat = ll.map(lambda v: v.get("lat")).astype(float)
        lon = ll.map(lambda v: v.get("lon")).astype(float)
        inside = lat.between(48.0, 49.5) & lon.between(1.5, 3.0)
        tags = df["qfap_tags"].fillna("").astype(str)
        out = pd.DataFrame({
            "event_id": df["id"].astype(str),
            "title": df["title"].astype("string").astype(object),
            "category": tags.str.split(";").str[0].replace("", None),
            "tags": tags.replace("", None),
            "date_start": pd.to_datetime(df["date_start"], utc=True, errors="coerce"),
            "date_end": pd.to_datetime(df["date_end"], utc=True, errors="coerce"),
            "lat": lat.where(inside), "lon": lon.where(inside),
            "address_zipcode": df["address_zipcode"].astype("string").astype(object),
            "price_type": df["price_type"].astype("string").astype(object),
        }).drop_duplicates("event_id")
        out = out.astype({"title": object, "address_zipcode": object, "price_type": object})
        out = out.where(out.notna(), None)
        out["lat"] = out["lat"].astype(float)
        out["lon"] = out["lon"].astype(float)
        return {"events": EVENTS.enforce(out)}

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        df = tables["events"].assign(source_id=self.source_id, batch_id=batch_id,
                                     last_seen_at=pd.Timestamp.now(tz="UTC"))
        cols = [c for c in df.columns if c not in ("event_id",)]
        return db.upsert(conn, "ops.events", df, keys=["event_id"], update_cols=cols)
