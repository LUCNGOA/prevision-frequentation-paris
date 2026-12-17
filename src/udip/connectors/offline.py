"""Sources hors ligne.

* `SnapshotConnector` : instantané RÉEL figé de la v0 (legacy/data/passages_quotidiens.csv), chargé
  uniquement si le flux Paris est injoignable lors de la toute première initialisation.
* `SyntheticConnector` : données **SYNTHÉTIQUES** (DATA_MODE=demo et tests). Toutes les lignes portent
  la source `synthetic_demo` et `is_synthetic = true` ; le dashboard affiche un bandeau d'avertissement.
"""
from __future__ import annotations

import io
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from udip import db
from udip.config import get_settings
from udip.connectors.base import Connector, FetchResult
from udip.connectors.mobility import load_mobility
from udip.contracts import COUNTER_DAILY, COUNTER_META, WEATHER

SNAPSHOT = Path(__file__).resolve().parents[3] / "legacy" / "data" / "passages_quotidiens.csv"


class SnapshotConnector(Connector):
    source_id = "paris_bike_counts_snapshot"
    domain = "mobility"

    def fetch(self) -> list[FetchResult]:
        data = SNAPSHOT.read_bytes()
        return [FetchResult("snapshot", data, "csv", "text/csv", {"file": str(SNAPSHOT.name)},
                            data.count(b"\n") - 1)]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        df = pd.read_csv(io.BytesIO(raw if isinstance(raw, bytes) else raw.read_bytes()), dtype={"id_compteur": str})
        daily = pd.DataFrame({"counter_id": df["id_compteur"], "site_id": df["id_compteur"].str.split("-").str[0],
                              "day": pd.to_datetime(df["date"]).dt.date, "count": df["passages"].astype(float),
                              "n_hours": pd.array([pd.NA] * len(df), dtype="Int64")})
        meta = (df.drop_duplicates("id_compteur")
                  .assign(site_id=lambda d: d["id_compteur"].str.split("-").str[0])
                  .rename(columns={"id_compteur": "counter_id", "nom": "site_name"})
                  .assign(counter_name=lambda d: d["site_name"], lat=np.nan, lon=np.nan, installation_date=None)
                  [COUNTER_META.column_names])
        return {"counter_daily": COUNTER_DAILY.enforce(daily), "counter_meta": COUNTER_META.enforce(meta)}

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        return load_mobility(conn, tables, batch_id, self.source_id)


# ---------------------------------------------------------------------- synthétique
SYN_SITES = [  # coordonnées plausibles dans Paris ; noms explicitement fictifs
    ("SYN01", "Site fictif A (centre)", 48.8580, 2.3470, 3200, 0.55),
    ("SYN02", "Site fictif B (gare)", 48.8760, 2.3580, 4100, 0.45),
    ("SYN03", "Site fictif C (quais)", 48.8530, 2.3650, 2600, 0.95),
    ("SYN04", "Site fictif D (bureaux)", 48.8920, 2.2380, 1800, 0.35),
    ("SYN05", "Site fictif E (résidentiel)", 48.8330, 2.3330, 1400, 0.70),
    ("SYN06", "Site fictif F (parc)", 48.8420, 2.4160, 900, 1.20),
    ("SYN07", "Site fictif G (commerce)", 48.8700, 2.3320, 2900, 0.80),
    ("SYN08", "Site fictif H (université)", 48.8460, 2.3440, 1700, 0.50),
]


def synthetic_frames(start: date, end: date, seed: int = 42) -> dict[str, pd.DataFrame]:
    """Génère des comptages et une météo fictifs mais structurellement réalistes (saisonnalité, semaine,
    jours fériés, pluie). Déterministe pour une graine donnée."""
    import holidays as hol

    rng = np.random.default_rng(seed)
    days = pd.date_range(start, end, freq="D")
    fr = hol.France(years=range(start.year, end.year + 2))
    doy = days.day_of_year.to_numpy()
    temp = 12 + 8 * np.sin(2 * np.pi * (doy - 110) / 365.25) + rng.normal(0, 2.5, len(days))
    rain = np.where(rng.random(len(days)) < 0.35, rng.gamma(1.4, 3.0, len(days)), 0.0)
    weather = pd.DataFrame({"day": days.date, "kind": "historical_forecast", "issued_on": days.date,
                            "temperature_mean": temp.round(1), "precipitation_sum": rain.round(1),
                            "wind_speed_max": rng.uniform(5, 35, len(days)).round(1),
                            "humidity_mean": rng.uniform(55, 95, len(days)).round(0),
                            "cloud_cover_mean": rng.uniform(10, 100, len(days)).round(0)})
    rows, meta = [], []
    season = 1 + 0.25 * np.sin(2 * np.pi * (doy - 100) / 365.25)
    is_hol = np.array([d in fr for d in days.date])
    for sid, name, lat, lon, base, we_ratio in SYN_SITES:
        dow = np.where(days.day_of_week >= 5, we_ratio, 1.0)
        y = base * season * dow * np.where(is_hol, 0.55, 1.0) * (1 - 0.025 * rain) * (1 + 0.01 * (temp - 12))
        y = np.maximum(0, y * rng.lognormal(0, 0.07, len(days))).round()
        for direction, share in (("N", 0.52), ("S", 0.48)):
            rows.append(pd.DataFrame({"counter_id": f"{sid}-{direction}", "site_id": sid, "day": days.date,
                                      "count": (y * share).round(), "n_hours": 24}))
            meta.append({"counter_id": f"{sid}-{direction}", "site_id": sid, "counter_name": f"{name} {direction}",
                         "site_name": name, "lat": lat, "lon": lon, "installation_date": None})
    daily = pd.concat(rows, ignore_index=True)
    daily["n_hours"] = daily["n_hours"].astype("Int64")
    holidays_df = pd.DataFrame({"day": sorted(d for d in fr if start <= d <= end + timedelta(days=400)),
                                "holiday_name": None})
    holidays_df["holiday_name"] = [fr.get(d) for d in holidays_df["day"]]
    return {"counter_daily": COUNTER_DAILY.enforce(daily), "counter_meta": COUNTER_META.enforce(pd.DataFrame(meta)),
            "weather": WEATHER.enforce(weather), "holidays": holidays_df}


class SyntheticConnector(Connector):
    source_id = "synthetic_demo"
    domain = "mobility"

    def fetch(self) -> list[FetchResult]:
        s = get_settings()
        params = {"start": s.history_start.isoformat(), "end": (date.today() - timedelta(days=1)).isoformat(),
                  "seed": 42, "warning": "DONNEES SYNTHETIQUES - NE PAS INTERPRETER COMME DES MESURES REELLES"}
        return [FetchResult("synthetic", json.dumps(params).encode(), "json", "application/json", params, None,
                            skip_if_unchanged=True)]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        p = json.loads(raw if isinstance(raw, bytes) else raw.read_bytes())
        return synthetic_frames(date.fromisoformat(p["start"]), date.fromisoformat(p["end"]), int(p["seed"]))

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        from udip.connectors.calendar import ensure_calendar_days, recompute_bridges
        n = load_mobility(conn, {"counter_daily": tables["counter_daily"], "counter_meta": tables["counter_meta"]},
                          batch_id, self.source_id)
        conn.execute(text("UPDATE ref.sites SET is_synthetic = true WHERE source_id = :s"), {"s": self.source_id})
        w = tables["weather"].assign(source_id=self.source_id, batch_id=batch_id)
        n += db.upsert(conn, "ops.weather", w, keys=["day", "kind", "issued_on"])
        ensure_calendar_days(conn)
        for d, name in tables["holidays"].itertuples(index=False, name=None):
            conn.execute(text("UPDATE ref.calendar_days SET is_holiday=true, holiday_name=:n WHERE day=:d"),
                         {"d": d, "n": name})
        recompute_bridges(conn)
        return n
