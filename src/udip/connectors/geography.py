"""SOURCE 5 — Géographie : arrondissements (Paris), gares/stations (IDFM), stations Vélib' (GBFS)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy.engine import Connection

from udip import db
from udip.connectors.base import Connector, FetchResult
from udip.contracts import STATIONS
from udip.sources import PARIS_ODS

ARR_URL = f"{PARIS_ODS}/arrondissements/exports/geojson"
IDFM_URL = ("https://data.iledefrance-mobilites.fr/api/explore/v2.1/catalog/datasets/emplacement-des-gares-idf/"
            "exports/json")
VELIB_URL = "https://velib-metropole-opendata.smovengo.cloud/opendata/Velib_Metropole/station_information.json"
# emprise Paris + petite couronne proche (les compteurs sont dans Paris)
BBOX = (48.80, 2.20, 48.92, 2.48)


class ArrondissementsConnector(Connector):
    source_id = "paris_arrondissements"
    domain = "geography"

    def fetch(self) -> list[FetchResult]:
        r = self.http.get(ARR_URL, expect="json", min_bytes=1000)
        return [FetchResult("arrondissements", r.content, "geojson", "application/geo+json", {},
                            len(r.json().get("features", [])))]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        gj = json.loads(raw if isinstance(raw, bytes) else raw.read_bytes())
        rows = [{"arrondissement": int(f["properties"]["c_ar"]), "name": str(f["properties"].get("l_ar")),
                 "geometry": f["geometry"]} for f in gj["features"]]
        df = pd.DataFrame(rows)
        if len(df) != 20 or set(df["arrondissement"]) != set(range(1, 21)):
            raise ValueError(f"référentiel arrondissements incomplet: {sorted(df['arrondissement'])}")
        return {"arrondissements": df}

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        df = tables["arrondissements"].copy()
        df["geometry"] = df["geometry"].map(json.dumps)
        raw = conn.connection.dbapi_connection
        with raw.cursor() as cur:
            for a, n, g in df.itertuples(index=False, name=None):
                cur.execute("INSERT INTO ref.arrondissements(arrondissement, name, geometry) VALUES (%s,%s,%s::jsonb) "
                            "ON CONFLICT (arrondissement) DO UPDATE SET name=EXCLUDED.name, geometry=EXCLUDED.geometry, "
                            "updated_at=now()", (a, n, g))
        return len(df)


class StationsConnector(Connector):
    source_id = "idfm_stations"
    domain = "geography"

    def fetch(self) -> list[FetchResult]:
        lat0, lon0, lat1, lon1 = BBOX
        p = {"select": "id_gares,nom_gares,mode,res_com,geo_point_2d",
             "where": f"in_bbox(geo_point_2d, {lat0}, {lon0}, {lat1}, {lon1})"}
        r = self.http.get(IDFM_URL, params=p, expect="json", min_bytes=100)
        return [FetchResult("stations", r.content, "json", "application/json", p, len(r.json()))]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        df = pd.DataFrame(json.loads(raw if isinstance(raw, bytes) else raw.read_bytes()))
        pt = df["geo_point_2d"].apply(lambda v: v if isinstance(v, dict) else {})
        out = pd.DataFrame({
            "station_id": "idfm:" + df["id_gares"].astype(str), "name": df["nom_gares"].astype(str),
            "kind": "rail", "mode": df["mode"].astype(str),
            "lat": pt.map(lambda v: v.get("lat")).astype(float), "lon": pt.map(lambda v: v.get("lon")).astype(float),
        }).dropna(subset=["lat", "lon"]).drop_duplicates("station_id")
        return {"stations": STATIONS.enforce(out)}

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        df = tables["stations"].assign(source_id=self.source_id, batch_id=batch_id)
        return db.upsert(conn, "ops.transport_stations", df, keys=["station_id"])


class VelibConnector(StationsConnector):
    source_id = "velib_stations"

    def fetch(self) -> list[FetchResult]:
        r = self.http.get(VELIB_URL, expect="json", min_bytes=100)
        n = len(r.json().get("data", {}).get("stations", []))
        return [FetchResult("velib", r.content, "json", "application/json", {}, n)]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        st = json.loads(raw if isinstance(raw, bytes) else raw.read_bytes())["data"]["stations"]
        df = pd.DataFrame(st)
        out = pd.DataFrame({
            "station_id": "velib:" + df["station_id"].astype(str), "name": df["name"].astype(str),
            "kind": "velib", "mode": "VELIB", "lat": df["lat"].astype(float), "lon": df["lon"].astype(float),
        })
        lat0, lon0, lat1, lon1 = BBOX
        out = out[out["lat"].between(lat0, lat1) & out["lon"].between(lon0, lon1)].drop_duplicates("station_id")
        return {"stations": STATIONS.enforce(out)}
