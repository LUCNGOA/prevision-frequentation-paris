"""Contrats de données explicites entre étapes (connecteur → transformation → entrepôt → features).

Un contrat fixe : colonnes obligatoires, types, nullabilité, bornes, valeurs autorisées et clé d'unicité.
`validate` renvoie la liste des violations ; `enforce` lève `ContractError` si le contrat n'est pas respecté.
C'est ce qui manquait à la v0 (download.py produisait `jour`/`name`, prepare.py attendait `date`/`nom`).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import pandas as pd


class ContractError(ValueError):
    pass


@dataclass(frozen=True)
class Column:
    name: str
    kind: str  # "str" | "float" | "int" | "date" | "datetime" | "bool"
    nullable: bool = False
    min: float | None = None
    max: float | None = None
    allowed: Sequence[str] | None = None


@dataclass(frozen=True)
class Contract:
    name: str
    columns: tuple[Column, ...]
    key: tuple[str, ...] = field(default_factory=tuple)

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]

    def validate(self, df: pd.DataFrame) -> list[str]:
        errors: list[str] = []
        missing = [c.name for c in self.columns if c.name not in df.columns]
        if missing:
            return [f"{self.name}: colonnes manquantes {missing} (reçu {list(df.columns)})"]
        for c in self.columns:
            s = df[c.name]
            if not c.nullable and s.isna().any():
                errors.append(f"{self.name}.{c.name}: {int(s.isna().sum())} valeurs nulles interdites")
            nn = s.dropna()
            if nn.empty:
                continue
            ok_type = {
                "str": lambda x: x.map(lambda v: isinstance(v, str)).all(),
                "float": lambda x: pd.api.types.is_numeric_dtype(x),
                "int": lambda x: pd.api.types.is_integer_dtype(x) or (pd.api.types.is_numeric_dtype(x) and (x % 1 == 0).all()),
                "date": lambda x: pd.api.types.is_datetime64_any_dtype(x) or x.map(lambda v: hasattr(v, "year")).all(),
                "datetime": lambda x: pd.api.types.is_datetime64_any_dtype(x),
                "bool": lambda x: pd.api.types.is_bool_dtype(x) or x.isin([True, False]).all(),
            }[c.kind](nn)
            if not ok_type:
                errors.append(f"{self.name}.{c.name}: type attendu {c.kind}, reçu {s.dtype}")
                continue
            if c.min is not None and (nn < c.min).any():
                errors.append(f"{self.name}.{c.name}: {int((nn < c.min).sum())} valeurs < {c.min}")
            if c.max is not None and (nn > c.max).any():
                errors.append(f"{self.name}.{c.name}: {int((nn > c.max).sum())} valeurs > {c.max}")
            if c.allowed is not None and not nn.isin(c.allowed).all():
                errors.append(f"{self.name}.{c.name}: valeurs hors domaine {sorted(set(nn) - set(c.allowed))[:5]}")
        if self.key and df.duplicated(list(self.key)).any():
            errors.append(f"{self.name}: {int(df.duplicated(list(self.key)).sum())} doublons sur la clé {self.key}")
        return errors

    def enforce(self, df: pd.DataFrame) -> pd.DataFrame:
        errs = self.validate(df)
        if errs:
            raise ContractError("; ".join(errs))
        return df[self.column_names]


# ---------------------------------------------------------------- contrats
COUNTER_DAILY = Contract("counter_daily", (
    Column("counter_id", "str"), Column("site_id", "str"), Column("day", "date"),
    Column("count", "float", min=0), Column("n_hours", "int", nullable=True, min=0, max=25),
), key=("counter_id", "day"))

COUNTER_META = Contract("counter_meta", (
    Column("counter_id", "str"), Column("site_id", "str"), Column("counter_name", "str", nullable=True),
    Column("site_name", "str", nullable=True), Column("lat", "float", nullable=True, min=48.0, max=49.5),
    Column("lon", "float", nullable=True, min=1.5, max=3.0), Column("installation_date", "date", nullable=True),
), key=("counter_id",))

SITE_DAILY = Contract("daily_footfall", (
    Column("site_id", "str"), Column("day", "date"), Column("footfall", "float", min=0),
    Column("n_counters", "int", min=1), Column("expected_counters", "int", min=1),
    Column("is_complete", "bool"), Column("is_anomaly", "bool"), Column("anomaly_reason", "str", nullable=True),
), key=("site_id", "day"))

WEATHER = Contract("weather", (
    Column("day", "date"), Column("kind", "str", allowed=("observed", "historical_forecast", "forecast")),
    Column("issued_on", "date"), Column("temperature_mean", "float", nullable=True, min=-40, max=50),
    Column("precipitation_sum", "float", nullable=True, min=0, max=300),
    Column("wind_speed_max", "float", nullable=True, min=0, max=250),
    Column("humidity_mean", "float", nullable=True, min=0, max=100),
    Column("cloud_cover_mean", "float", nullable=True, min=0, max=100),
), key=("day", "kind", "issued_on"))

HOLIDAYS = Contract("holidays", (Column("day", "date"), Column("holiday_name", "str")), key=("day",))

SCHOOL_HOLIDAYS = Contract("school_holidays", (
    Column("start_day", "date"), Column("end_day", "date"), Column("name", "str"),
), key=("start_day", "name"))

EVENTS = Contract("events", (
    Column("event_id", "str"), Column("title", "str", nullable=True), Column("category", "str", nullable=True),
    Column("tags", "str", nullable=True), Column("date_start", "datetime", nullable=True),
    Column("date_end", "datetime", nullable=True), Column("lat", "float", nullable=True, min=48.0, max=49.5),
    Column("lon", "float", nullable=True, min=1.5, max=3.0), Column("address_zipcode", "str", nullable=True),
    Column("price_type", "str", nullable=True),
), key=("event_id",))

STATIONS = Contract("transport_stations", (
    Column("station_id", "str"), Column("name", "str", nullable=True), Column("kind", "str", allowed=("rail", "velib")),
    Column("mode", "str", nullable=True), Column("lat", "float", min=48.0, max=49.5), Column("lon", "float", min=1.5, max=3.0),
), key=("station_id",))
