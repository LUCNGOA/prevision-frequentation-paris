"""Contrôles de qualité des données (solution légère, sans Great Expectations : ~250 Mo de dépendances
évitées sur une machine 8 Go). Dimensions : fraîcheur, complétude, unicité, cohérence, validité,
intégrité référentielle, volume. Résultats → meta.data_quality_results ; un échec lève une alerte
mais ne bloque pas les autres sources."""
from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text

from udip import db
from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger(__name__)


@dataclass
class CheckResult:
    dataset: str
    check_name: str
    dimension: str
    status: str  # pass | warn | fail
    observed_value: float | None
    threshold: str
    source_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def _grade(value: float | None, warn: float, fail: float, higher_is_worse: bool = True) -> str:
    if value is None:
        return "fail"
    if higher_is_worse:
        return "fail" if value > fail else ("warn" if value > warn else "pass")
    return "fail" if value < fail else ("warn" if value < warn else "pass")


# freshness : (avertissement, échec) en heures depuis la dernière ingestion réussie
FRESHNESS_H = {
    "paris_bike_counts_live": (36, 96), "paris_bike_counts_counters": (200, 800),
    "open_meteo_historical_forecast": (36, 96), "open_meteo_forecast": (30, 72), "paris_events": (36, 120),
    "gouv_jours_feries": (24 * 40, 24 * 400), "education_school_holidays": (24 * 40, 24 * 400),
    "paris_arrondissements": (24 * 40, 24 * 400), "idfm_stations": (24 * 40, 24 * 400),
    "velib_stations": (24 * 40, 24 * 400), "synthetic_demo": (24 * 400, 24 * 800),
}


def check_source_freshness() -> list[CheckResult]:
    df = db.read_df("""SELECT source_id, extract(epoch FROM now() - last_success_at)/3600 AS hours
                       FROM meta.v_source_status WHERE n_batches > 0""")
    out = []
    for sid, hours in df.itertuples(index=False, name=None):
        if sid not in FRESHNESS_H:
            continue
        w, f = FRESHNESS_H[sid]
        h = None if hours is None else float(hours)
        out.append(CheckResult(f"source:{sid}", "hours_since_last_success", "freshness", _grade(h, w, f),
                               h, f"warn>{w}h fail>{f}h", sid))
    return out


def check_footfall() -> list[CheckResult]:
    s = get_settings()
    out: list[CheckResult] = []
    lag = db.scalar("SELECT current_date - max(day) FROM ops.daily_footfall")
    out.append(CheckResult("daily_footfall", "days_since_last_observation", "freshness",
                           _grade(None if lag is None else float(lag), 5, 10), None if lag is None else float(lag),
                           "warn>5j fail>10j (la source publie avec 2-4 jours de retard)"))
    comp = db.scalar("""SELECT avg(CASE WHEN f.is_complete THEN 1.0 ELSE 0 END) FROM ops.daily_footfall f
                        JOIN ref.sites s USING (site_id)
                        WHERE s.is_eligible AND f.day > (SELECT max(day) FROM ops.daily_footfall) - 28""")
    out.append(CheckResult("daily_footfall", "complete_share_28d", "completeness",
                           _grade(None if comp is None else float(comp), 0.9, 0.7, higher_is_worse=False),
                           None if comp is None else float(comp), "warn<0.90 fail<0.70"))
    anom = db.scalar("""SELECT avg(CASE WHEN is_anomaly THEN 1.0 ELSE 0 END) FROM ops.daily_footfall
                        WHERE day > (SELECT max(day) FROM ops.daily_footfall) - 28""")
    out.append(CheckResult("daily_footfall", "anomaly_share_28d", "validity",
                           _grade(None if anom is None else float(anom), 0.08, 0.25),
                           None if anom is None else float(anom), "warn>0.08 fail>0.25"))
    neg = db.scalar("SELECT count(*) FROM ops.counter_daily WHERE count < 0 OR count > 200000")
    out.append(CheckResult("counter_daily", "out_of_range_counts", "validity", "pass" if neg == 0 else "fail",
                           float(neg or 0), "= 0 (0 ≤ comptage ≤ 200 000/jour)"))
    dup = db.scalar("""SELECT count(*) FROM (SELECT site_id, day FROM ops.daily_footfall
                       GROUP BY 1,2 HAVING count(*) > 1) d""")
    out.append(CheckResult("daily_footfall", "duplicate_site_day", "uniqueness", "pass" if dup == 0 else "fail",
                           float(dup or 0), "= 0"))
    orphan = db.scalar("""SELECT count(*) FROM ops.counter_daily d LEFT JOIN ref.counters c USING (counter_id)
                          WHERE c.counter_id IS NULL""")
    nocoord = db.scalar("SELECT count(*) FROM ref.sites WHERE is_eligible AND (lat IS NULL OR lon IS NULL)")
    out.append(CheckResult("counter_daily", "orphan_counters", "referential_integrity",
                           "pass" if orphan == 0 else "fail", float(orphan or 0), "= 0"))
    out.append(CheckResult("ref.sites", "eligible_sites_without_coordinates", "referential_integrity",
                           "pass" if nocoord == 0 else "warn", float(nocoord or 0), "= 0 (sinon pas de variables géo)"))
    # volume : nombre de sites observés le dernier jour vs médiane des 28 jours précédents
    vol = db.read_df("""SELECT day, count(*) n FROM ops.daily_footfall
                        WHERE day > (SELECT max(day) FROM ops.daily_footfall) - 29 GROUP BY day ORDER BY day""")
    if len(vol) >= 8:
        ratio = float(vol["n"].iloc[-1] / vol["n"].iloc[:-1].median())
        out.append(CheckResult("daily_footfall", "sites_last_day_vs_median", "volume",
                               _grade(ratio, 0.9, 0.6, higher_is_worse=False), ratio, "warn<0.9 fail<0.6"))
    # cohérence : recouvrement archive / flux courant au niveau site × jour
    cons = db.read_df("""
        WITH a AS (SELECT c.site_id, d.day, sum(d.count) v FROM ops.counter_daily d JOIN ref.counters c USING (counter_id)
                   WHERE d.source_id='paris_bike_counts_archive' GROUP BY 1,2),
             l AS (SELECT c.site_id, d.day, sum(d.count) v FROM ops.counter_daily d JOIN ref.counters c USING (counter_id)
                   WHERE d.source_id='paris_bike_counts_live' GROUP BY 1,2)
        SELECT sum(abs(a.v - l.v)) / nullif(sum(a.v), 0) AS rel, count(*) AS n FROM a JOIN l USING (site_id, day)""")
    if len(cons) and cons["n"].iloc[0]:
        rel = float(cons["rel"].iloc[0])
        out.append(CheckResult("counter_daily", "archive_vs_live_overlap_rel_diff", "consistency",
                               _grade(rel, 0.02, 0.10), rel, "warn>2% fail>10%",
                               details={"overlap_site_days": int(cons["n"].iloc[0])}))
    else:
        out.append(CheckResult("counter_daily", "archive_vs_live_overlap_rel_diff", "consistency", "pass", None,
                               "n/a", details={"note": "pas de recouvrement archive/flux en base"}))
    _ = s
    return out


def check_weather() -> list[CheckResult]:
    s = get_settings()
    cov = db.read_df("""
        SELECT count(DISTINCT w.day)::float / greatest(1, (current_date - 2 - CAST(:h AS date))) AS share
        FROM ops.weather w WHERE w.kind IN ('historical_forecast','observed')
          AND w.day >= CAST(:h AS date) AND w.day <= current_date - 2""", {"h": s.history_start})
    share = float(cov["share"].iloc[0]) if len(cov) else 0.0
    out = [CheckResult("weather", "historical_coverage", "completeness",
                       _grade(min(share, 1.0), 0.98, 0.9, higher_is_worse=False), share, "warn<0.98 fail<0.90")]
    nfc = db.scalar("""SELECT count(*) FROM ops.weather WHERE kind='forecast'
                       AND issued_on = (SELECT max(issued_on) FROM ops.weather WHERE kind='forecast')
                       AND day > issued_on""")
    out.append(CheckResult("weather", "forecast_days_available", "completeness",
                           _grade(float(nfc or 0), 7, 3, higher_is_worse=False), float(nfc or 0),
                           "warn<7 fail<3 jours futurs"))
    return out


def check_calendar() -> list[CheckResult]:
    n = db.scalar("SELECT count(*) FROM ref.calendar_days WHERE day BETWEEN current_date AND current_date + 60")
    hol = db.scalar("SELECT count(*) FROM ref.calendar_days WHERE is_holiday AND day >= current_date - 365")
    sch = db.scalar("SELECT count(*) FROM ref.calendar_days WHERE is_school_holiday AND day >= current_date - 365")
    return [
        CheckResult("calendar", "future_days_present", "completeness",
                    "pass" if (n or 0) >= 61 else "fail", float(n or 0), ">= 61"),
        CheckResult("calendar", "holidays_last_365d", "validity",
                    "pass" if 9 <= (hol or 0) <= 13 else "warn", float(hol or 0), "9 à 13 jours fériés/an"),
        CheckResult("calendar", "school_holiday_days_last_365d", "validity",
                    "pass" if 90 <= (sch or 0) <= 140 else "warn", float(sch or 0), "90 à 140 jours"),
    ]


def check_events_geo() -> list[CheckResult]:
    ev = db.read_df("""SELECT count(*) n, avg(CASE WHEN lat IS NULL THEN 1.0 ELSE 0 END) no_geo
                       FROM ops.events""")
    n, no_geo = int(ev["n"].iloc[0]), ev["no_geo"].iloc[0]
    out = [CheckResult("events", "events_without_valid_coordinates", "validity",
                       _grade(None if no_geo is None else float(no_geo), 0.4, 0.8) if n else "warn",
                       None if no_geo is None else float(no_geo), "warn>40% fail>80%", "paris_events",
                       {"n_events": n})]
    geo = db.read_df("""SELECT count(*) FILTER (WHERE s.is_eligible) eligible,
                               count(g.site_id) FILTER (WHERE s.is_eligible AND g.arrondissement IS NOT NULL) with_arr
                        FROM ref.sites s LEFT JOIN ref.geographic_features g USING (site_id)""")
    el, wa = int(geo["eligible"].iloc[0]), int(geo["with_arr"].iloc[0])
    ratio = (wa / el) if el else None
    out.append(CheckResult("geographic_features", "eligible_sites_with_arrondissement", "referential_integrity",
                           _grade(ratio, 0.95, 0.7, higher_is_worse=False) if el else "warn", ratio,
                           "warn<95% fail<70%"))
    return out


SUITES: dict[str, Callable[[], list[CheckResult]]] = {
    "sources": check_source_freshness, "footfall": check_footfall, "weather": check_weather,
    "calendar": check_calendar, "events_geo": check_events_geo,
}


def run_checks(suites: list[str] | None = None, run_id: str | None = None) -> list[CheckResult]:
    """Exécute les suites demandées ; une suite qui plante produit un résultat `fail` sans arrêter les autres."""
    results: list[CheckResult] = []
    for name in suites or list(SUITES):
        try:
            results.extend(SUITES[name]())
        except Exception as exc:
            log.exception("suite qualité %s en erreur", name)
            results.append(CheckResult(name, "suite_execution", "validity", "fail", None, "pas d'exception",
                                       details={"error": str(exc)[:500]}))
    rid = run_id or str(uuid.uuid4())
    with db.get_engine().begin() as c:
        for r in results:
            c.execute(text("""INSERT INTO meta.data_quality_results(run_id, dataset, source_id, check_name, dimension,
                              status, observed_value, threshold, details)
                              VALUES (:run, :ds, :src, :cn, :dim, :st, :v, :th, CAST(:det AS jsonb))"""),
                      {"run": rid, "ds": r.dataset, "src": r.source_id, "cn": r.check_name, "dim": r.dimension,
                       "st": r.status, "v": r.observed_value, "th": r.threshold, "det": json.dumps(r.details)})
    fails = [r for r in results if r.status == "fail"]
    if fails:
        db.raise_alert("warning", "data_quality", f"{len(fails)} contrôle(s) qualité en échec",
                       {"checks": [f"{r.dataset}.{r.check_name}={r.observed_value}" for r in fails]})
    log.info("quality checks=%d pass=%d warn=%d fail=%d", len(results),
             sum(r.status == "pass" for r in results), sum(r.status == "warn" for r in results), len(fails))
    return results
