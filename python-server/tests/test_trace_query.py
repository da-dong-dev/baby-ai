"""trace 查询层：排序、耗时、状态、脱敏、缺失。"""
from datetime import datetime, timedelta, timezone

import pytest

from app.core import tracer
from app.core.trace_query import get_trace, tool_calls_for

START = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch, tmp_path):
    path = str(tmp_path / "sessions.db")
    monkeypatch.setattr(tracer, "SESSION_DB_PATH", path)
    return path


def _span(
    *,
    trace_id: str = "t1",
    name: str,
    offset_ms: int = 0,
    duration_ms: int = 100,
    attrs: dict | None = None,
) -> None:
    started = START + timedelta(milliseconds=offset_ms)
    tracer.record_span(
        name,
        trace_id=trace_id,
        start_at=started,
        end_at=started + timedelta(milliseconds=duration_ms),
        attrs=attrs,
    )


def test_get_trace_sorts_by_start_and_computes_duration(db):
    _span(name="generate:llm", offset_ms=200, duration_ms=300)
    _span(name="intent:classify", offset_ms=0, duration_ms=50)
    _span(name="retrieval:hybrid", offset_ms=50, duration_ms=150)

    trace = get_trace("t1")

    assert [s["name"] for s in trace["spans"]] == [
        "intent:classify",
        "retrieval:hybrid",
        "generate:llm",
    ]
    assert trace["spans"][0]["duration_ms"] == 50
    assert trace["duration_ms"] == 500
    assert trace["status"] == "ok"


def test_get_trace_missing_returns_none(db):
    assert get_trace("nope") is None


def test_unfinished_span_marks_error_and_null_duration(db):
    # record_span 总会补 end_at；未结束的行只可能来自异常中断时直接写入，
    # 所以这里绕过它插一行 end_at = NULL。
    conn = tracer.connect()
    conn.execute(
        "INSERT INTO trace_span (trace_id, span_id, name, start_at, end_at)"
        " VALUES (?, ?, ?, ?, NULL)",
        ("t1", "span-1", "generate:llm", START.isoformat()),
    )
    conn.commit()
    conn.close()

    trace = get_trace("t1")

    assert trace["status"] == "error"
    assert trace["spans"][0]["end_at"] is None
    assert trace["spans"][0]["duration_ms"] is None


def test_failed_stage_marks_error(db):
    _span(name="retrieval:hybrid", attrs={"ok": False, "error": "TimeoutError"})

    assert get_trace("t1")["status"] == "error"


def test_slow_trace(db):
    _span(name="generate:llm", duration_ms=4000)

    assert get_trace("t1")["status"] == "slow"


def test_attrs_are_scrubbed(db):
    _span(
        name="context:summarize",
        attrs={
            "user_id": "visitor_abc",
            "session_id": "s-1",
            "file_id": "f-1",
            "note": "x" * 80,
            "batch": 12,
        },
    )

    attrs = get_trace("t1")["spans"][0]["attrs"]

    assert "user_id" not in attrs
    assert "session_id" not in attrs
    assert "file_id" not in attrs
    assert attrs["batch"] == 12
    assert attrs["note"].endswith("…") and len(attrs["note"]) == 51


def test_other_trace_ids_are_isolated(db):
    _span(trace_id="t1", name="intent:classify")
    _span(trace_id="t2", name="rerank:bge")

    assert [s["name"] for s in get_trace("t1")["spans"]] == ["intent:classify"]
    assert [s["name"] for s in get_trace("t2")["spans"]] == ["rerank:bge"]


def test_tool_calls_only_actual_mcp_execution(db):
    # 决策/计划不是调用；只有 tool:mcp:<name> 才算实际执行
    _span(name="tool:gate", attrs={"run": True, "reason": "weather"})
    _span(name="tool:plan", attrs={"tool": "get_weather"})
    _span(name="tool:mcp:get_weather", attrs={"tool_ok": True, "code": "ok"})

    assert tool_calls_for("t1") == [{"name": "get_weather", "code": "ok"}]


def test_tool_calls_empty_without_execution(db):
    _span(name="tool:gate", attrs={"run": False})
    assert tool_calls_for("t1") == []
