"""Variables géographiques par site : arrondissement (point dans polygone), distance au centre,
gare la plus proche, densité de stations ferrées et Vélib' (indicateur de points d'intérêt)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from shapely.geometry import Point, shape

from udip import db
from udip.logging_utils import get_logger
from udip.sources import PARIS_CENTER

log = get_logger(__name__)
EARTH_M = 6_371_000.0


def haversine_m(lat1: np.ndarray, lon1: np.ndarray, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dlat, dlon = p2 - p1, np.radians(lon2) - np.radians(lon1)
    a = np.sin(dlat / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlon / 2) ** 2
    return 2 * EARTH_M * np.arcsin(np.sqrt(a))


def zone_type(dist_km: float) -> str:
    """Classification dérivée (documentée) : centre < 2,5 km de l'Hôtel de Ville, intermédiaire < 5 km."""
    return "centre" if dist_km < 2.5 else ("intermédiaire" if dist_km < 5 else "périphérie")


def compute_site_geo(sites: pd.DataFrame, arr: pd.DataFrame, stations: pd.DataFrame) -> pd.DataFrame:
    polys = [(int(a), n, shape(g if isinstance(g, dict) else json.loads(g)))
             for a, n, g in arr[["arrondissement", "name", "geometry"]].itertuples(index=False, name=None)]
    rail = stations[stations["kind"] == "rail"]
    rail = rail.drop_duplicates("name") if len(rail) else rail
    velib = stations[stations["kind"] == "velib"]
    rows = []
    for sid, lat, lon in sites[["site_id", "lat", "lon"]].itertuples(index=False, name=None):
        pt = Point(lon, lat)
        a = next(((num, name) for num, name, p in polys if p.contains(pt)), (None, None))
        d_center = float(haversine_m(np.array(lat), np.array(lon), np.array(PARIS_CENTER[0]),
                                     np.array(PARIS_CENTER[1]))) / 1000
        if len(rail):
            dr = haversine_m(np.full(len(rail), lat), np.full(len(rail), lon), rail["lat"].to_numpy(),
                             rail["lon"].to_numpy())
            i = int(np.argmin(dr))
            nearest, nearest_name, n500 = float(dr[i]), str(rail["name"].iloc[i]), int((dr <= 500).sum())
        else:
            nearest, nearest_name, n500 = np.nan, None, None
        nv = (int((haversine_m(np.full(len(velib), lat), np.full(len(velib), lon), velib["lat"].to_numpy(),
                               velib["lon"].to_numpy()) <= 500).sum()) if len(velib) else None)
        rows.append({"site_id": sid, "arrondissement": a[0], "arrondissement_name": a[1],
                     "zone_type": zone_type(d_center), "dist_center_km": round(d_center, 3),
                     "nearest_station_m": None if np.isnan(nearest) else round(nearest, 1),
                     "nearest_station": nearest_name, "n_stations_500m": n500, "n_velib_500m": nv})
    return pd.DataFrame(rows)


def build_geographic_features() -> int:
    sites = db.read_df("SELECT site_id, lat, lon FROM ref.sites WHERE lat IS NOT NULL AND lon IS NOT NULL")
    if sites.empty:
        return 0
    arr = db.read_df("SELECT arrondissement, name, geometry FROM ref.arrondissements")
    stations = db.read_df("SELECT name, kind, lat, lon FROM ops.transport_stations")
    df = compute_site_geo(sites, arr, stations) if len(arr) else sites[["site_id"]].assign(
        dist_center_km=[float(haversine_m(np.array(a), np.array(b), np.array(PARIS_CENTER[0]),
                                          np.array(PARIS_CENTER[1]))) / 1000 for a, b in sites[["lat", "lon"]].to_numpy()])
    if "zone_type" not in df:
        df["zone_type"] = df["dist_center_km"].map(zone_type)
    with db.get_engine().begin() as c:
        n = db.upsert(c, "ref.geographic_features", df.assign(computed_at=pd.Timestamp.now(tz="UTC")),
                      keys=["site_id"])
    log.info("geographic features sites=%d", n)
    return n
