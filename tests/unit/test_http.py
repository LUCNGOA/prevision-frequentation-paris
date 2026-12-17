"""Client HTTP : retries, limites de requêtes, erreurs, cache (aucun appel réseau)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import requests

from udip.http import HttpClient, RateLimitedError, SourceUnavailableError


class FakeResp:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.status_code, self.content, self.headers = status, body, headers or {}
        self.text = body.decode(errors="ignore")


class FakeSession:
    def __init__(self, seq: list[Any]) -> None:
        self.seq, self.calls = list(seq), 0

    def get(self, *a: Any, **k: Any) -> FakeResp:
        self.calls += 1
        item = self.seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def client(seq: list[Any], **kw: Any) -> HttpClient:
    c = HttpClient(timeout=1, max_retries=3, backoff=0.0, min_interval=0.0, **kw)
    c.session = FakeSession(seq)  # type: ignore[assignment]
    return c


def test_retry_then_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    c = client([FakeResp(503, b"busy"), requests.ConnectionError("down"), FakeResp(200, b'{"ok": 1}')])
    r = c.get("http://x", expect="json")
    assert r.json() == {"ok": 1} and r.attempts == 3


def test_rate_limit_respects_retry_after_and_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: waits.append(s))
    c = client([FakeResp(429, b"slow", {"Retry-After": "7"})] * 3)
    with pytest.raises(RateLimitedError):
        c.get("http://x")
    assert 7.0 in waits


def test_non_retryable_error_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    c = client([FakeResp(404, b"nope")])
    with pytest.raises(SourceUnavailableError, match="404"):
        c.get("http://x")
    assert c.session.calls == 1  # type: ignore[attr-defined]


def test_error_json_body_with_http_200_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    body = b'{"error": true, "reason": "Daily API request limit exceeded"}'
    c = client([FakeResp(200, body)] * 3)
    with pytest.raises(SourceUnavailableError, match="limit"):
        c.get("http://x", expect="json")


def test_cache_avoids_second_call(tmp_path: Path) -> None:
    c = client([FakeResp(200, b"a,b\n1,2\n")], cache_dir=tmp_path)
    c.get("http://x", params={"q": 1}, cache_ttl_s=3600, expect="csv")
    r = c.get("http://x", params={"q": 1}, cache_ttl_s=3600, expect="csv")
    assert r.from_cache and c.session.calls == 1  # type: ignore[attr-defined]
