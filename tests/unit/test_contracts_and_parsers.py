"""Contrats de données et parseurs des connecteurs (hors ligne)."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from udip.connectors.calendar import HolidaysConnector, SchoolHolidaysConnector
from udip.connectors.events import EventsConnector
from udip.connectors.mobility import parse_archive_zip, parse_live_csv, to_number
from udip.connectors.offline import SnapshotConnector, synthetic_frames
from udip.connectors.weather import WeatherConnector
from udip.contracts import COUNTER_DAILY, ContractError


def test_v0_contract_mismatch_is_detected() -> None:
    """La v0 produisait `jour`/`name` alors que prepare.py attendait `date`/`nom` : le contrat le refuse."""
    v0_download_output = pd.DataFrame({"id_compteur": ["1-2"], "name": ["x"], "jour": ["2025-01-01"],
                                       "passages": [10]})
    errs = COUNTER_DAILY.validate(v0_download_output)
    assert errs and "colonnes manquantes" in errs[0]
    with pytest.raises(ContractError):
        COUNTER_DAILY.enforce(v0_download_output)


def test_contract_detects_negative_duplicates_and_nulls() -> None:
    df = pd.DataFrame({"counter_id": ["a", "a", "b"], "site_id": ["s", "s", None],
                       "day": pd.to_datetime(["2025-01-01", "2025-01-01", "2025-01-02"]).date,
                       "count": [1.0, -3.0, 2.0], "n_hours": [24, 24, 30]})
    errs = " | ".join(COUNTER_DAILY.validate(df))
    assert "valeurs < 0" in errs and "doublons" in errs and "nulles" in errs and "> 25" in errs


def test_to_number_handles_non_breaking_space_thousands() -> None:
    s = to_number(pd.Series(["1 049", "12", "1 200", "3,5", "abc"]))
    assert s.tolist()[:4] == [1049.0, 12.0, 1200.0, 3.5] and pd.isna(s.iloc[4])


def test_parse_live_csv() -> None:
    raw = ("﻿id_compteur,nom_compteur,id,name,day,count,n_hours\n"
           "100003096-353242251,97 av SO-NE,100003096,97 av,2025-11-17,1758.0,23\n"
           "100003096-353242251,97 av SO-NE,100003096,97 av,2025-11-18,1636.0,24\n").encode()
    t = parse_live_csv(raw)
    d = t["counter_daily"]
    assert list(d["site_id"].unique()) == ["100003096"] and d["count"].sum() == 3394.0
    assert t["counter_meta"]["counter_id"].tolist() == ["100003096-353242251"]


def test_parse_live_csv_rejects_broken_contract() -> None:
    with pytest.raises(ValueError, match="contrat"):
        parse_live_csv(b"id_compteur,name,jour,passages\n1-2,x,2025-01-01,3\n")


def _archive(tmp_path: Path) -> Path:
    header = ('"Identifiant du compteur","Nom du compteur","Identifiant du site de comptage",'
              '"Nom du site de comptage","Comptage horaire","Date et heure de comptage",'
              '"Date d\'installation du site de comptage","Lien vers photo du site de comptage",'
              '"Coordonnées géographiques"\n')
    rows = []
    for h in range(24):
        rows.append(f'"1-11","A N","1","Site A",{10 + h},2025-03-30 {h:02d}:00:00.000 +0200,2012-02-22 00:00:00.000,'
                    f'"[\'x\']","48.83504, 2.33314"\n')
    rows.append('"1-12","A S","1","Site A","1 049",2025-03-30 08:00:00.000 +0200,2012-02-22 00:00:00.000,'
                '"[]","48.83504, 2.33314"\n')
    p = tmp_path / "2025.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("2025-comptage.csv", (header + "".join(rows)).encode("latin-1"))
    return p


def test_parse_archive_zip_streams_and_aggregates_local_day(tmp_path: Path) -> None:
    t = parse_archive_zip(_archive(tmp_path), chunksize=7)  # petits blocs : teste la réagrégation
    d = t["counter_daily"].set_index("counter_id")
    assert d.loc["1-11", "count"] == sum(10 + h for h in range(24)) and d.loc["1-11", "n_hours"] == 24
    assert d.loc["1-12", "count"] == 1049.0
    assert str(d.loc["1-11", "day"]) == "2025-03-30"  # jour local (horodatage +0200)
    m = t["counter_meta"].set_index("counter_id")
    assert m.loc["1-11", "lat"] == pytest.approx(48.83504) and m.loc["1-11", "site_id"] == "1"


def test_weather_error_payload_is_never_data() -> None:
    """Le data/meteo.json de la v0 contenait une réponse d'erreur : elle doit être rejetée."""
    err = json.dumps({"error": True, "reason": "Daily API request limit exceeded."}).encode()
    with pytest.raises(ValueError):
        WeatherConnector().parse(err, "historical_forecast", {})


def test_weather_parse_forecast_sets_issue_date() -> None:
    payload = {"daily": {"time": ["2026-12-17", "2026-12-18"], "temperature_2m_mean": [5.1, None],
                         "precipitation_sum": [0.0, 1.2], "wind_speed_10m_max": [10, 12],
                         "relative_humidity_2m_mean": [80, 85], "cloud_cover_mean": [90, 100]}}
    w = WeatherConnector().parse(json.dumps(payload).encode(), "forecast", {"issued_on": "2026-12-17"})["weather"]
    assert (w["kind"] == "forecast").all() and str(w["issued_on"].iloc[0]) == "2026-12-17" and len(w) == 2


def test_school_holidays_converted_to_paris_local_days() -> None:
    raw = json.dumps([{"description": "Vacances d'Hiver", "start_date": "2024-02-09T23:00:00+00:00",
                       "end_date": "2024-02-25T23:00:00+00:00", "zones": "Zone C", "population": "-"},
                      {"description": "Vacances d'Hiver", "start_date": "2024-02-09T23:00:00+00:00",
                       "end_date": "2024-02-25T23:00:00+00:00", "zones": "Zone C", "population": "Élèves"}]).encode()
    df = SchoolHolidaysConnector().parse(raw, "school_holidays", {})["school_holidays"]
    assert len(df) == 1 and str(df["start_day"].iloc[0]) == "2024-02-10" and str(df["end_day"].iloc[0]) == "2024-02-26"


def test_holidays_parse() -> None:
    df = HolidaysConnector().parse(b'{"2026-12-25": "Jour de No\\u00ebl", "2026-01-01": "1er janvier"}', "h", {})
    assert df["holidays"]["day"].astype(str).tolist() == ["2026-01-01", "2026-12-25"]


def test_events_without_coordinates_kept_but_not_geolocated() -> None:
    raw = json.dumps([{"id": 1, "title": "A", "date_start": "2026-12-20T10:00:00+00:00", "date_end": None,
                       "lat_lon": {"lat": 0.0, "lon": 0.0}, "qfap_tags": "Concert;Jazz", "address_zipcode": "75004",
                       "price_type": "gratuit"},
                      {"id": 2, "title": "B", "date_start": None, "date_end": None,
                       "lat_lon": {"lat": 48.86, "lon": 2.35}, "qfap_tags": None, "address_zipcode": None,
                       "price_type": None}]).encode()
    ev = EventsConnector().parse(raw, "events", {})["events"].set_index("event_id")
    assert pd.isna(ev.loc["1", "lat"]) and ev.loc["1", "category"] == "Concert" and ev.loc["2", "lat"] == 48.86


def test_snapshot_parse_matches_counter_contract() -> None:
    raw = b"id_compteur,nom,date,passages\n100003096-353242251,97 av,2025-11-16,757.0\n"
    t = SnapshotConnector().parse(raw, "snapshot", {})
    assert t["counter_daily"]["site_id"].tolist() == ["100003096"]


def test_synthetic_frames_are_deterministic_and_flagged() -> None:
    from datetime import date
    a = synthetic_frames(date(2024, 1, 1), date(2024, 3, 1), seed=1)
    b = synthetic_frames(date(2024, 1, 1), date(2024, 3, 1), seed=1)
    pd.testing.assert_frame_equal(a["counter_daily"], b["counter_daily"])
    assert a["counter_meta"]["site_name"].str.contains("fictif").all()


def test_csv_validation_rejects_json_error_body() -> None:
    from udip.http import HttpClient
    with pytest.raises(ValueError):
        HttpClient._validate(b'{"error_code": "ODSQLError"}', "csv", 1, "u", None)
    _ = io
