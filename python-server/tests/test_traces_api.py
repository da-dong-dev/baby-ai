"""Trace API：开关、404、响应接线。

查询与脱敏由 `test_trace_query.py` 覆盖；这里只验证 HTTP 行为。
"""
import pytest
from fastapi.testclient import TestClient

from app.api import traces as traces_api
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(traces_api, "TRACE_API_ENABLED", True)


def test_disabled_returns_404(client, monkeypatch):
    monkeypatch.setattr(traces_api, "TRACE_API_ENABLED", False)

    assert client.get("/api/traces/t1").status_code == 404


def test_missing_trace_returns_404(client, enabled, monkeypatch):
    monkeypatch.setattr(traces_api, "get_trace", lambda trace_id: None)

    assert client.get("/api/traces/nope").status_code == 404


def test_returns_trace(client, enabled, monkeypatch):
    payload = {
        "trace_id": "t1",
        "started_at": "2026-12-02T10:00:00+00:00",
        "duration_ms": 500,
        "status": "ok",
        "spans": [{"span_id": "s1", "name": "intent:classify", "attrs": {"ok": True}}],
    }
    seen: dict = {}

    def fake_get(trace_id):
        seen["trace_id"] = trace_id
        return payload

    monkeypatch.setattr(traces_api, "get_trace", fake_get)

    response = client.get("/api/traces/t1")

    assert response.status_code == 200
    assert response.json() == payload
    assert seen == {"trace_id": "t1"}


def test_trace_id_length_is_limited(client, enabled):
    assert client.get("/api/traces/" + "x" * 65).status_code == 422
