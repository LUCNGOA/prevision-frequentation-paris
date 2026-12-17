"""Contrat commun des connecteurs : fetch (brut, tel que reçu) → parse (DataFrames sous contrat) → load (SQL)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy.engine import Connection

from udip.http import HttpClient


@dataclass
class FetchResult:
    """Une réponse brute d'une source, conservée telle quelle dans raw/."""

    dataset: str
    payload: bytes | Path
    ext: str
    content_type: str
    params: dict[str, Any] = field(default_factory=dict)
    n_records: int | None = None
    #: si False, un contenu identique au dernier lot réussi est quand même retraité (ex. fenêtre glissante)
    skip_if_unchanged: bool = True


class Connector(ABC):
    """Un connecteur par source. Aucune méthode ne doit masquer une erreur de récupération."""

    source_id: str
    domain: str  # mobility | weather | calendar | events | geography

    def __init__(self, http: HttpClient | None = None) -> None:
        self.http = http or HttpClient()

    @abstractmethod
    def fetch(self) -> list[FetchResult]:
        """Interroge la source (incrémental quand possible). Lève SourceUnavailableError en cas d'échec."""

    @abstractmethod
    def parse(self, raw: bytes | Path, dataset: str, params: dict[str, Any]) -> dict[str, pd.DataFrame]:
        """Transforme le brut en tables harmonisées validées par contrat."""

    @abstractmethod
    def load(self, conn: Connection, tables: dict[str, pd.DataFrame], batch_id: str) -> int:
        """Charge dans PostgreSQL (upsert idempotent) ; renvoie le nombre de lignes écrites."""
