"""SOURCE 3 — Calendrier officiel : jours fériés (api.gouv.fr) et vacances scolaires zone C / Paris
(data.education.gouv.fr). Les ponts sont dérivés : jour ouvré coincé entre un férié et un week-end."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from udip.config import get_settings
from udip.connectors.base import Connector, FetchResult
from udip.contracts import HOLIDAYS, SCHOOL_HOLIDAYS

HOLIDAYS_URL = "https://calendrier.api.gouv.fr/jours-feries/metropole.json"
SCHOOL_URL = ("https://data.education.gouv.fr/api/explore/v2.1/catalog/datasets/fr-en-calendrier-scolaire/"
              "exports/json")
CALENDAR_HORIZON_DAYS = 400


class HolidaysConnector(Connector):
    source_id = "gouv_jours_feries"
    domain = "calendar"

    def fetch(self) -> list[FetchResult]:
        r = self.http.get(HOLIDAYS_URL, expect="json", min_bytes=20)
        return [FetchResult("holidays", r.content, "json", "application/json", {}, len(r.json()))]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        data = json.loads(raw if isinstance(raw, bytes) else raw.read_bytes())
        df = pd.DataFrame({"day": pd.to_datetime(list(data.keys())).date, "holiday_name": list(data.values())})
        return {"holidays": HOLIDAYS.enforce(df.sort_values("day"))}

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        df = tables["holidays"]
        ensure_calendar_days(conn)
        lo, hi = df["day"].min(), df["day"].max()
        conn.execute(text("UPDATE ref.calendar_days SET is_holiday=false, holiday_name=NULL WHERE day BETWEEN :a AND :b"),
                     {"a": lo, "b": hi})
        for d, name in df.itertuples(index=False, name=None):
            conn.execute(text("UPDATE ref.calendar_days SET is_holiday=true, holiday_name=:n, updated_at=now() "
                              "WHERE day=:d"), {"d": d, "n": name})
        recompute_bridges(conn)
        return len(df)


class SchoolHolidaysConnector(Connector):
    source_id = "education_school_holidays"
    domain = "calendar"

    def fetch(self) -> list[FetchResult]:
        p = {"where": 'location="Paris"', "select": "description,start_date,end_date,zones,population,annee_scolaire"}
        r = self.http.get(SCHOOL_URL, params=p, expect="json", min_bytes=20)
        return [FetchResult("school_holidays", r.content, "json", "application/json", p, len(r.json()))]

    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        df = pd.DataFrame(json.loads(raw if isinstance(raw, bytes) else raw.read_bytes()))
        if df.empty:
            raise ValueError("calendrier scolaire vide")
        # horodatages UTC de minuit Paris : conversion en jour local ; end_date = jour de reprise (exclu)
        tz = get_settings().timezone
        start = pd.to_datetime(df["start_date"], utc=True).dt.tz_convert(tz).dt.date
        end = pd.to_datetime(df["end_date"], utc=True).dt.tz_convert(tz).dt.date
        out = pd.DataFrame({"start_day": start, "end_day": end, "name": df["description"].astype(str)})
        out = out.drop_duplicates(["start_day", "name"]).sort_values("start_day")
        return {"school_holidays": SCHOOL_HOLIDAYS.enforce(out)}

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        df = tables["school_holidays"]
        ensure_calendar_days(conn)
        lo, hi = df["start_day"].min(), df["end_day"].max()
        conn.execute(text("UPDATE ref.calendar_days SET is_school_holiday=false, school_holiday_name=NULL "
                          "WHERE day BETWEEN :a AND :b"), {"a": lo, "b": hi})
        for s, e, name in df.itertuples(index=False, name=None):
            conn.execute(text("UPDATE ref.calendar_days SET is_school_holiday=true, school_holiday_name=:n, "
                              "updated_at=now() WHERE day >= :s AND day < :e"), {"s": s, "e": e, "n": name})
        return len(df)


def ensure_calendar_days(conn: Connection, start: date | None = None, end: date | None = None) -> None:
    """Crée les jours manquants (jour de semaine, week-end) de history_start à aujourd'hui + 400 j."""
    start = start or get_settings().history_start - timedelta(days=60)
    end = end or date.today() + timedelta(days=CALENDAR_HORIZON_DAYS)
    conn.execute(text("""
        INSERT INTO ref.calendar_days(day, day_of_week, is_weekend)
        SELECT d::date, (extract(isodow FROM d)::int - 1), extract(isodow FROM d) >= 6
        FROM generate_series(CAST(:a AS date), CAST(:b AS date), interval '1 day') d
        ON CONFLICT (day) DO NOTHING"""), {"a": start, "b": end})


def recompute_bridges(conn: Connection) -> None:
    conn.execute(text("""
        UPDATE ref.calendar_days c SET is_bridge = (
            NOT c.is_weekend AND NOT c.is_holiday AND (
              (EXISTS (SELECT 1 FROM ref.calendar_days p WHERE p.day = c.day - 1 AND p.is_holiday)
               AND EXISTS (SELECT 1 FROM ref.calendar_days n WHERE n.day = c.day + 1 AND n.is_weekend))
              OR
              (EXISTS (SELECT 1 FROM ref.calendar_days n WHERE n.day = c.day + 1 AND n.is_holiday)
               AND EXISTS (SELECT 1 FROM ref.calendar_days p WHERE p.day = c.day - 1 AND p.is_weekend))))"""))
