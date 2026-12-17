"""SOURCE 1 — Mobilité : comptages vélo de la Ville de Paris.

Trois jeux :
* `counters`      : métadonnées des compteurs (coordonnées, installation) ;
* `daily_live`    : 13 mois glissants, agrégés par compteur × jour **heure de Paris** (paramètre timezone ;
                    la v0 agrégeait par jour UTC) — requête incrémentale ;
* `archive_YYYY`  : archives annuelles (ZIP, CSV horaire latin-1 ~2 Go), lues en flux.

Constats vérifiés (17/12/2026) qui fondent l'harmonisation au niveau *site* :
* un même canal physique peut porter des identifiants différents entre archive et flux courant
  (ex. 100003096-101003096 dans l'archive 2025 = 100003096-353242251 dans le flux) ;
* au niveau site (somme des canaux) archive et flux concordent : 810/820 sites-jours identiques
  sur 01-10/12/2025, écart absolu relatif 0,13 % ;
* l'archive contient parfois des nombres formatés avec un espace insécable ("1 049").
"""
from __future__ import annotations

import csv
import io
import tempfile
import unicodedata
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from udip import db
from udip.config import get_settings
from udip.connectors.base import Connector, FetchResult
from udip.contracts import COUNTER_DAILY, COUNTER_META
from udip.http import SourceUnavailableError
from udip.logging_utils import get_logger
from udip.sources import PARIS_ODS

log = get_logger(__name__)
LIVE = f"{PARIS_ODS}/comptage-velo-donnees-compteurs/exports/csv"
COUNTERS = f"{PARIS_ODS}/comptage-velo-compteurs/exports/json"
ARCHIVE = f"{PARIS_ODS}/comptage-velo-historique-donnees-compteurs/attachments"
LIVE_WINDOW_DAYS = 400
OVERLAP_DAYS = 3  # on recharge les 3 derniers jours : la source corrige parfois les jours récents
SOURCE_PRIORITY = {"paris_bike_counts_archive": 3, "paris_bike_counts_live": 2, "paris_bike_counts_snapshot": 1}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return " ".join(s.replace('"', "").split())


def to_number(s: pd.Series) -> pd.Series:
    """'1 049' / '1 049' / '12,0' -> float ; valeurs illisibles -> NaN (comptées par le contrôle qualité)."""
    return pd.to_numeric(s.astype(str).str.replace(" ", "", regex=False).str.replace(" ", "", regex=False)
                         .str.replace(",", ".", regex=False), errors="coerce")


class MobilityConnector(Connector):
    source_id = "paris_bike_counts_live"
    domain = "mobility"

    # ------------------------------------------------------------------ fetch
    def fetch(self) -> list[FetchResult]:
        return [self._fetch_counters(), self._fetch_live()]

    def _fetch_counters(self) -> FetchResult:
        r = self.http.get(COUNTERS, params={"select": "id_compteur,nom_compteur,id,name,installation_date,coordinates"},
                          expect="json", min_bytes=50)
        return FetchResult("counters", r.content, "json", "application/json", {}, len(r.json()))

    def _fetch_live(self) -> FetchResult:
        last = db.scalar("SELECT max(day) FROM ops.counter_daily WHERE source_id = :s", {"s": self.source_id})
        start = (last - timedelta(days=OVERLAP_DAYS)) if last else date.today() - timedelta(days=LIVE_WINDOW_DAYS)
        start = max(start, get_settings().history_start)
        params = {
            "select": "id_compteur, nom_compteur, id, name, sum(sum_counts) as count, count(*) as n_hours",
            "group_by": "id_compteur, nom_compteur, id, name, date_format(date,'yyyy-MM-dd') as day",
            "where": f"date >= '{start.isoformat()}'",
            "timezone": "Europe/Paris",
            "delimiter": ",",
        }
        r = self.http.get(LIVE, params=params, expect="csv", min_bytes=30)
        n = max(r.content.count(b"\n") - 1, 0)
        return FetchResult("daily_live", r.content, "csv", "text/csv", {"since": start.isoformat()}, n,
                           skip_if_unchanged=True)

    # ------------------------------------------------------------------ parse
    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        if dataset == "counters":
            return {"counter_meta": parse_counters(raw if isinstance(raw, bytes) else raw.read_bytes())}
        if dataset == "daily_live":
            return parse_live_csv(raw if isinstance(raw, bytes) else raw.read_bytes())
        if dataset.startswith("archive_"):
            assert isinstance(raw, Path)
            return parse_archive_zip(raw)
        raise ValueError(f"jeu inconnu {dataset}")

    # ------------------------------------------------------------------ load
    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        return load_mobility(conn, tables, batch_id, self.source_id)


class ArchiveConnector(MobilityConnector):
    """Archives annuelles : téléchargées une seule fois (checkpoint par année + taille distante)."""

    source_id = "paris_bike_counts_archive"

    def fetch(self) -> list[FetchResult]:
        s = get_settings()
        out = []
        for year in range(s.history_start.year, date.today().year):
            ck = db.get_checkpoint(f"mobility_archive:{year}")
            if ck and ck.get("status") == "processed":
                continue
            url = None
            for suffix in ("zip", "csv_zip"):
                cand = f"{ARCHIVE}/{year}_comptage_velo_donnees_compteurs_{suffix}"
                try:
                    tmp = Path(tempfile.mkdtemp()) / f"{year}.zip"
                    self.http.get(cand, expect="zip", min_bytes=10_000, stream_to=tmp)
                    url = cand
                    break
                except SourceUnavailableError as exc:
                    log.info("archive %s indisponible via %s (%s)", year, suffix, str(exc)[:80])
            if url is None:
                log.warning("archive %s non publiée : la fenêtre glissante couvre la période récente", year)
                continue
            out.append(FetchResult(f"archive_{year}", tmp, "zip", "application/zip", {"year": year, "url": url}))
        return out

    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        n = load_mobility(conn, tables, batch_id, self.source_id)
        year = int(tables["counter_daily"]["day"].min().year) if len(tables["counter_daily"]) else None
        if year:
            db.set_checkpoint(f"mobility_archive:{year}", {"status": "processed", "batch_id": batch_id}, conn=conn)
        return n


# ====================================================================== parseurs (purs, testables hors ligne)
def parse_counters(raw: bytes) -> pd.DataFrame:
    import json
    recs = json.loads(raw)
    df = pd.DataFrame(recs)
    if df.empty:
        raise ValueError("métadonnées compteurs vides")
    coords = df["coordinates"].apply(lambda c: c if isinstance(c, dict) else {})
    out = pd.DataFrame({
        "counter_id": df["id_compteur"].astype(str),
        "site_id": df["id"].astype("Int64").astype(str),
        "counter_name": df["nom_compteur"].astype(str),
        "site_name": df["name"].astype(str),
        "lat": coords.map(lambda c: c.get("lat")).astype(float),
        "lon": coords.map(lambda c: c.get("lon")).astype(float),
        "installation_date": pd.to_datetime(df["installation_date"], errors="coerce").dt.date,
    }).drop_duplicates("counter_id")
    return COUNTER_META.enforce(out)


def parse_live_csv(raw: bytes) -> dict[str, pd.DataFrame]:
    df = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig", dtype=str)
    expected = {"id_compteur", "nom_compteur", "id", "name", "day", "count", "n_hours"}
    if not expected <= set(df.columns):
        raise ValueError(f"contrat flux courant rompu : colonnes {list(df.columns)}")
    df = df.dropna(subset=["id_compteur", "day"])
    daily = pd.DataFrame({
        "counter_id": df["id_compteur"],
        "site_id": df["id"].str.split(".").str[0],
        "day": pd.to_datetime(df["day"]).dt.date,
        "count": to_number(df["count"]),
        "n_hours": to_number(df["n_hours"]).astype("Int64"),
    }).dropna(subset=["count"])
    meta = (df.drop_duplicates("id_compteur")
              .assign(site_id=lambda d: d["id"].str.split(".").str[0])
              .rename(columns={"id_compteur": "counter_id", "nom_compteur": "counter_name", "name": "site_name"})
              [["counter_id", "site_id", "counter_name", "site_name"]]
              .assign(lat=float("nan"), lon=float("nan"), installation_date=None))
    return {"counter_daily": COUNTER_DAILY.enforce(daily), "counter_meta": COUNTER_META.enforce(meta)}


_ARCHIVE_COLS = {
    "identifiant du compteur": "counter_id", "nom du compteur": "counter_name",
    "identifiant du site de comptage": "site_id", "nom du site de comptage": "site_name",
    "comptage horaire": "count", "date et heure de comptage": "ts",
    "date d'installation du site de comptage": "installation_date", "coordonnees geographiques": "coords",
}


def parse_archive_zip(path: Path, chunksize: int = 250_000) -> dict[str, pd.DataFrame]:
    """Lit en flux le CSV horaire d'une archive annuelle et l'agrège par compteur × jour local.

    L'horodatage est en heure locale avec décalage ("2025-05-06 14:00:00.000 +0200") : les 10 premiers
    caractères donnent directement le jour de Paris. Mémoire bornée par `chunksize`.
    """
    with zipfile.ZipFile(path) as z:
        member = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        with z.open(member) as fh:
            head = fh.read(4096).decode("latin-1")
        sep = csv.Sniffer().sniff(head.splitlines()[0], delimiters=",;").delimiter
        header = next(csv.reader([head.splitlines()[0]], delimiter=sep))
        mapping = {h: _ARCHIVE_COLS[_norm(h)] for h in header if _norm(h) in _ARCHIVE_COLS}
        need = {"counter_id", "site_id", "count", "ts"}
        if not need <= set(mapping.values()):
            raise ValueError(f"contrat archive rompu : en-tête {header}")
        usecols = list(mapping)
        parts, metas = [], []
        with z.open(member) as fh:
            reader = pd.read_csv(fh, sep=sep, encoding="latin-1", usecols=usecols, dtype=str, chunksize=chunksize)
            for ch in reader:
                ch = ch.rename(columns=mapping)
                ch["day"] = ch["ts"].str.slice(0, 10)
                ch["count"] = to_number(ch["count"])
                parts.append(ch.groupby(["counter_id", "site_id", "day"], as_index=False)
                             .agg(count=("count", "sum"), n_hours=("count", "count")))
                metas.append(ch.drop_duplicates("counter_id"))
    daily = (pd.concat(parts).groupby(["counter_id", "site_id", "day"], as_index=False)
             .agg(count=("count", "sum"), n_hours=("n_hours", "sum")))
    daily["day"] = pd.to_datetime(daily["day"], errors="coerce").dt.date
    daily = daily.dropna(subset=["day"])
    daily["n_hours"] = daily["n_hours"].clip(upper=25).astype("Int64")
    meta = pd.concat(metas).drop_duplicates("counter_id")
    latlon = meta.get("coords", pd.Series(index=meta.index, dtype=str)).fillna("").str.split(",", expand=True)
    meta_out = pd.DataFrame({
        "counter_id": meta["counter_id"], "site_id": meta["site_id"],
        "counter_name": meta.get("counter_name"), "site_name": meta.get("site_name"),
        "lat": pd.to_numeric(latlon[0], errors="coerce") if 0 in latlon else float("nan"),
        "lon": pd.to_numeric(latlon[1], errors="coerce") if 1 in latlon else float("nan"),
        "installation_date": pd.to_datetime(meta.get("installation_date", pd.Series(dtype=str)).str.slice(0, 10),
                                            errors="coerce").dt.date,
    })
    # lignes d'archive sans identifiant (rares) : inexploitables, écartées explicitement
    meta_out = meta_out.dropna(subset=["counter_id", "site_id"])
    daily = daily.dropna(subset=["counter_id", "site_id"])
    return {"counter_daily": COUNTER_DAILY.enforce(daily), "counter_meta": COUNTER_META.enforce(meta_out)}


# ====================================================================== chargement SQL
def upsert_sites_counters(conn: Connection, meta: pd.DataFrame, source_id: str) -> None:
    """Crée/complète sites et compteurs sans écraser une information connue par une valeur nulle."""
    if meta.empty:
        return
    sites = (meta.sort_values("lat", na_position="last").drop_duplicates("site_id")
             .assign(name=lambda d: d["site_name"].fillna(d["site_id"]))[["site_id", "name", "lat", "lon"]])
    rows = [tuple(db._py(v) for v in r) + (source_id,) for r in sites.itertuples(index=False, name=None)]
    raw = conn.connection.dbapi_connection
    from psycopg2.extras import execute_values
    with raw.cursor() as cur:
        execute_values(cur, """
            INSERT INTO ref.sites(site_id, name, lat, lon, source_id) VALUES %s
            ON CONFLICT (site_id) DO UPDATE SET
              name = COALESCE(EXCLUDED.name, ref.sites.name),
              lat = COALESCE(EXCLUDED.lat, ref.sites.lat),
              lon = COALESCE(EXCLUDED.lon, ref.sites.lon),
              updated_at = now()""", rows)
        crow = [tuple(db._py(v) for v in r) + (source_id,) for r in
                meta[["counter_id", "site_id", "counter_name", "lat", "lon", "installation_date"]]
                .itertuples(index=False, name=None)]
        execute_values(cur, """
            INSERT INTO ref.counters(counter_id, site_id, name, lat, lon, installation_date, source_id) VALUES %s
            ON CONFLICT (counter_id) DO UPDATE SET
              name = COALESCE(EXCLUDED.name, ref.counters.name),
              lat = COALESCE(EXCLUDED.lat, ref.counters.lat),
              lon = COALESCE(EXCLUDED.lon, ref.counters.lon),
              installation_date = COALESCE(EXCLUDED.installation_date, ref.counters.installation_date),
              updated_at = now()""", crow)


def load_mobility(conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str, source_id: str) -> int:
    meta = tables.get("counter_meta", pd.DataFrame())
    daily = tables.get("counter_daily", pd.DataFrame())
    if len(daily):
        # compteurs présents dans les comptages mais absents des métadonnées : référencés a minima
        known = set(meta["counter_id"]) if len(meta) else set()
        extra = daily.loc[~daily["counter_id"].isin(known), ["counter_id", "site_id"]].drop_duplicates("counter_id")
        if len(extra):
            extra = extra.assign(counter_name=None, site_name=None, lat=float("nan"), lon=float("nan"),
                                 installation_date=None)
            meta = pd.concat([meta, extra], ignore_index=True) if len(meta) else extra
    upsert_sites_counters(conn, meta, source_id)
    if daily.empty:
        return len(meta)
    d = daily.drop(columns=["site_id"]).assign(source_id=source_id, batch_id=batch_id)
    prio = SOURCE_PRIORITY.get(source_id, 0)
    # une source moins prioritaire n'écrase pas une donnée consolidée (archive > flux > instantané)
    where = ("(CASE ops.counter_daily.source_id WHEN 'paris_bike_counts_archive' THEN 3 "
             "WHEN 'paris_bike_counts_live' THEN 2 WHEN 'paris_bike_counts_snapshot' THEN 1 ELSE 0 END) "
             f"<= {prio}")
    n = db.upsert(conn, "ops.counter_daily", d, keys=["counter_id", "day"], where=where)
    conn.execute(text("""
        UPDATE ref.counters c SET first_day = s.mn, last_day = s.mx
        FROM (SELECT counter_id, min(day) mn, max(day) mx FROM ops.counter_daily GROUP BY counter_id) s
        WHERE s.counter_id = c.counter_id"""))
    return n
