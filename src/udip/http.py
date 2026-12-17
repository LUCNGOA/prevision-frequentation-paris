"""Client HTTP robuste : timeouts, retries avec backoff exponentiel, respect de Retry-After,
espacement minimal entre requêtes par hôte, validation des réponses et cache disque optionnel."""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger(__name__)
RETRYABLE = {408, 425, 429, 500, 502, 503, 504}


class SourceUnavailableError(RuntimeError):
    """La source n'a pas pu fournir de données valides (après retries)."""


class RateLimitedError(SourceUnavailableError):
    """La source a refusé la requête pour dépassement de quota."""


@dataclass
class HttpResponse:
    url: str
    status: int
    content: bytes
    headers: dict[str, str]
    elapsed_s: float
    attempts: int
    from_cache: bool = False

    def json(self) -> Any:
        return json.loads(self.content)


@dataclass
class HttpClient:
    timeout: float = field(default_factory=lambda: get_settings().http_timeout)
    max_retries: int = field(default_factory=lambda: get_settings().http_max_retries)
    backoff: float = field(default_factory=lambda: get_settings().http_backoff)
    min_interval: float = field(default_factory=lambda: get_settings().http_min_interval)
    cache_dir: Path | None = None
    user_agent: str = "udip-open-data-client/1.0 (+https://github.com/LUCNGOA/prevision-frequentation-paris)"
    _last_call: dict[str, float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    session: requests.Session = field(default_factory=requests.Session)

    def _throttle(self, host: str) -> None:
        with self._lock:
            wait = self._last_call.get(host, 0.0) + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_call[host] = time.monotonic()

    def _cache_path(self, url: str, params: dict[str, Any] | None) -> Path | None:
        if self.cache_dir is None:
            return None
        key = hashlib.sha256((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()[:32]
        return self.cache_dir / key

    def get(self, url: str, params: dict[str, Any] | None = None, *, cache_ttl_s: float | None = None,
            expect: str | None = None, min_bytes: int = 1, stream_to: Path | None = None) -> HttpResponse:
        """GET avec retries. `expect` ∈ {"json","csv","zip",None} déclenche une validation du contenu.

        Lève `RateLimitedError` (429 persistant) ou `SourceUnavailableError` : jamais de réponse
        d'erreur silencieusement transformée en donnée.
        """
        cpath = self._cache_path(url, params)
        if cpath is not None and cache_ttl_s is not None and cpath.exists() \
                and time.time() - cpath.stat().st_mtime < cache_ttl_s:
            log.info("http cache-hit url=%s", url)
            return HttpResponse(url, 200, cpath.read_bytes(), {}, 0.0, 0, from_cache=True)

        host = urlparse(url).netloc
        last_err = "?"
        for attempt in range(1, self.max_retries + 1):
            self._throttle(host)
            t0 = time.monotonic()
            try:
                r = self.session.get(url, params=params, timeout=self.timeout, stream=stream_to is not None,
                                     headers={"User-Agent": self.user_agent})
                if r.status_code == 200:
                    content = self._read(r, stream_to)
                    self._validate(content, expect, min_bytes, url, stream_to)
                    if cpath is not None:
                        cpath.parent.mkdir(parents=True, exist_ok=True)
                        cpath.write_bytes(content)
                    log.info("http ok url=%s bytes=%d attempt=%d", url, len(content) if stream_to is None
                             else stream_to.stat().st_size, attempt)
                    return HttpResponse(url, 200, content, dict(r.headers), time.monotonic() - t0, attempt)
                last_err = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code not in RETRYABLE:
                    raise SourceUnavailableError(f"{url} -> {last_err}")
                delay = self._retry_after(r) or self.backoff ** attempt + random.uniform(0, 1)
                if r.status_code == 429 and attempt == self.max_retries:
                    raise RateLimitedError(f"{url} -> quota dépassé ({last_err})")
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                delay = self.backoff ** attempt + random.uniform(0, 1)
            except ValueError as exc:  # contenu invalide (validation)
                last_err = str(exc)
                delay = self.backoff ** attempt
            log.warning("http retry url=%s attempt=%d/%d err=%s wait=%.1fs", url, attempt, self.max_retries,
                        last_err[:160], delay)
            if attempt < self.max_retries:
                time.sleep(min(delay, 60))
        raise SourceUnavailableError(f"{url} indisponible après {self.max_retries} tentatives: {last_err}")

    @staticmethod
    def _read(r: requests.Response, stream_to: Path | None) -> bytes:
        if stream_to is None:
            return r.content
        stream_to.parent.mkdir(parents=True, exist_ok=True)
        tmp = stream_to.with_suffix(stream_to.suffix + ".part")
        with tmp.open("wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
        tmp.replace(stream_to)
        return b""

    @staticmethod
    def _retry_after(r: requests.Response) -> float | None:
        v = r.headers.get("Retry-After")
        try:
            return float(v) if v else None
        except ValueError:
            return None

    @staticmethod
    def _validate(content: bytes, expect: str | None, min_bytes: int, url: str, stream_to: Path | None) -> None:
        if stream_to is not None:
            size = stream_to.stat().st_size
            if size < min_bytes:
                raise ValueError(f"fichier trop petit ({size} o) pour {url}")
            if expect == "zip":
                with stream_to.open("rb") as fh:
                    if fh.read(2) != b"PK":
                        raise ValueError(f"contenu non-ZIP pour {url}")
            return
        if len(content) < min_bytes:
            raise ValueError(f"réponse trop courte ({len(content)} o) pour {url}")
        if expect == "json":
            data = json.loads(content)
            # Open-Meteo et d'autres renvoient {"error": true, "reason": ...} : c'est une erreur, pas une donnée
            if isinstance(data, dict) and data.get("error") is True:
                raise ValueError(f"réponse d'erreur de l'API: {data.get('reason')}")
        elif expect == "csv":
            head = content[:200].lower()
            if head.lstrip().startswith((b"{", b"<")):
                raise ValueError(f"réponse non-CSV pour {url}: {content[:120]!r}")
