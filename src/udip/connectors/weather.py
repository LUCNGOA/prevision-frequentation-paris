"""SOURCE 2 — Météo Open-Meteo (point Hôtel de Ville).

* `historical_forecast` : prévisions archivées, utilisées pour l'entraînement et le backtest
  (au lieu des observations : on n'entraîne pas sur une information « parfaite » indisponible à la prévision).
* `forecast` : prévision 8 jours capturée chaque jour (`issued_on` = date de capture) ; c'est la seule
  météo utilisée pour prévoir J+1..J+7 → aucune fuite temporelle.
Une réponse d'erreur (`{"error": true}`) n'est jamais enregistrée comme donnée (cf. data/meteo.json de la v0).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy.engine import Connection

from udip import db
from udip.config import get_settings
from udip.connectors.base import Connector, FetchResult
from udip.contracts import WEATHER
from udip.sources import PARIS_CENTER

DAILY = "temperature_2m_mean,precipitation_sum,wind_speed_10m_max,relative_humidity_2m_mean,cloud_cover_mean"
HIST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
FCST_URL = "https://api.open-meteo.com/v1/forecast"
RENAME = {"time": "day", "temperature_2m_mean": "temperature_mean", "precipitation_sum": "precipitation_sum",
          "wind_speed_10m_max": "wind_speed_max", "relative_humidity_2m_mean": "humidity_mean",
          "cloud_cover_mean": "cloud_cover_mean"}


class WeatherConnector(Connector):
    source_id = "open_meteo_historical_forecast"
    domain = "weather"

    def fetch(self) -> list[FetchResult]:
        s = get_settings()
        today = date.today()
        last = db.scalar("SELECT max(day) FROM ops.weather WHERE kind='historical_forecast'")
        start = max(s.history_start, (last - timedelta(days=5)) if last else s.history_start)
        end = today - timedelta(days=1)
        base = {"latitude": PARIS_CENTER[0], "longitude": PARIS_CENTER[1], "daily": DAILY, "timezone": s.timezone}
        out = []
        # fenêtres de 6 mois : une requête de plusieurs années expire côté Open-Meteo
        while start <= end:
            stop = min(end, start + timedelta(days=182))
            p = {**base, "start_date": start.isoformat(), "end_date": stop.isoformat()}
            r = self.http.get(HIST_URL, params=p, expect="json", min_bytes=50)
            out.append(FetchResult("historical_forecast", r.content, "json", "application/json", p,
                                   len(r.json()["daily"]["time"])))
            start = stop + timedelta(days=1)
        return out

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        data = json.loads(raw if isinstance(raw, bytes) else raw.read_bytes())
        if not isinstance(data, dict) or "daily" not in data:
            raise ValueError(f"réponse météo invalide: {str(data)[:200]}")
        df = pd.DataFrame(data["daily"]).rename(columns=RENAME)
        df["day"] = pd.to_datetime(df["day"]).dt.date
        kind = "forecast" if dataset == "forecast" else "historical_forecast"
        issued = date.fromisoformat(params["issued_on"]) if kind == "forecast" else None
        df["kind"] = kind
        df["issued_on"] = issued if issued else df["day"]
        # jours sans aucune variable (fin de série non encore publiée) : écartés
        vals = [c for c in RENAME.values() if c != "day"]
        df = df.dropna(subset=vals, how="all")
        return {"weather": WEATHER.enforce(df)}

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        df = tables["weather"].assign(source_id=self.source_id, batch_id=batch_id)
        return db.upsert(conn, "ops.weather", df, keys=["day", "kind", "issued_on"])


class WeatherForecastConnector(WeatherConnector):
    source_id = "open_meteo_forecast"

    def fetch(self) -> list[FetchResult]:
        s = get_settings()
        today = date.today()
        p = {"latitude": PARIS_CENTER[0], "longitude": PARIS_CENTER[1], "daily": DAILY, "timezone": s.timezone,
             "forecast_days": 9}
        r = self.http.get(FCST_URL, params=p, expect="json", min_bytes=50)
        return [FetchResult("forecast", r.content, "json", "application/json", {**p, "issued_on": today.isoformat()},
                            len(r.json()["daily"]["time"]), skip_if_unchanged=False)]
