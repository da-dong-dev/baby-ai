"""trace_span 落库：字段、trace_id 上下文、写失败不影响主流程。"""
import sqlite3

import pytest

from app.core import tracer


@pytest.fixture
def db(monkeypatch, tmp_path):
    path = str(tmp_path / "sessions.db")
    monkeypatch.setattr(tracer, "SESSION_DB_PATH", path)
    tracer._connect().close()   # 先建表：跳过写入的用例也要能查
    return path


def _rows(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(
            "SELECT trace_id, span_id, name, start_at, end_at, attrs FROM trace_span"
        ).fetchall()
    finally:
        conn.close()


def test_record_span_writes_row(db):
    token = tracer.trace_id_var.set("trace-1")
    try:
        tracer.record_span("intent:classify", attrs={"intent": "illness"})
    finally:
        tracer.trace_id_var.reset(token)

    rows = _rows(db)
    assert len(rows) == 1
    trace_id, span_id, name, start_at, end_at, attrs = rows[0]
    assert trace_id == "trace-1"
    assert len(span_id) == 16
    assert name == "intent:classify"
    assert start_at and end_at
    assert '"illness"' in attrs


def test_no_trace_id_skips_write(db):
    tracer.record_span("retrieval:hybrid")

    assert _rows(db) == []


def test_explicit_trace_id_overrides_context(db):
    tracer.record_span("rerank:bge", trace_id="trace-2")

    assert _rows(db)[0][0] == "trace-2"


def test_trace_span_context_manager(db, monkeypatch):
    token = tracer.trace_id_var.set("trace-3")
    try:
        with tracer.trace_span("generate:llm", stream=True):
            pass
    finally:
        tracer.trace_id_var.reset(token)

    rows = _rows(db)
    assert rows[0][2] == "generate:llm"
    assert '"stream": true' in rows[0][5]


def test_write_failure_never_raises(db, monkeypatch):
    def broken():
        raise sqlite3.OperationalError("db is locked")

    monkeypatch.setattr(tracer, "_connect", broken)

    tracer.record_span("context:budget", trace_id="trace-4")   # 不抛


def test_trace_span_records_error_and_reraises(db):
    import pytest

    token = tracer.trace_id_var.set("trace-err")
    try:
        with pytest.raises(RuntimeError):
            with tracer.trace_span("retrieval:hybrid", top_k=20) as stage:
                stage["hits"] = 3
                raise RuntimeError("chroma down")
    finally:
        tracer.trace_id_var.reset(token)

    attrs = _rows(db)[0][5]
    assert '"ok": false' in attrs
    assert "RuntimeError" in attrs
    assert '"hits": 3' in attrs


def test_trace_span_marks_success(db):
    token = tracer.trace_id_var.set("trace-ok")
    try:
        with tracer.trace_span("rerank:bge", tier="bge") as stage:
            stage["docs"] = 5
    finally:
        tracer.trace_id_var.reset(token)

    attrs = _rows(db)[0][5]
    assert '"ok": true' in attrs
    assert '"tier": "bge"' in attrs
    assert '"docs": 5' in attrs


def test_trace_id_propagates_into_threadpool(db):
    """检索跑在线程池里：contextvar 必须跟着过去，否则 span 全丢。"""
    import asyncio

    from starlette.concurrency import run_in_threadpool

    token = tracer.trace_id_var.set("trace-thread")
    try:
        asyncio.run(run_in_threadpool(tracer.record_span, "retrieval:hybrid"))
    finally:
        tracer.trace_id_var.reset(token)

    assert _rows(db)[0][0] == "trace-thread"


def test_trace_span_records_client_cancellation(db):
    """流式被取消抛的是 GeneratorExit（不是 Exception），也要有 span。"""
    import pytest

    token = tracer.trace_id_var.set("trace-cancel")
    try:
        with pytest.raises(GeneratorExit):
            with tracer.trace_span("generate:llm", stream=True):
                raise GeneratorExit
    finally:
        tracer.trace_id_var.reset(token)

    attrs = _rows(db)[0][5]
    assert '"ok": false' in attrs
    assert "GeneratorExit" in attrs
