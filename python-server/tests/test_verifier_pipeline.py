"""审查 Agent 接入：非流式替换、流式追加、失败放行、缓存不污染。"""
import asyncio
import json

import pytest

from app.models.chat import ChatMessage, Reference
from app.services import chat_service
from app.services.agents import verifier
from app.services.agents.verifier import REFUSAL_TEXT, VerifierResult


@pytest.fixture(autouse=True)
def _clean_cache():
    chat_service.answer_cache.clear()
    yield
    chat_service.answer_cache.clear()


@pytest.fixture
def refs():
    return [Reference(id="d1", text="腋温 38.5℃ 以上可考虑退烧药", score=0.05)]


def _stub_context(monkeypatch, refs, intent="illness", cacheable=True):
    monkeypatch.setattr(
        chat_service,
        "get_rag_context",
        lambda *a, **k: (
            [ChatMessage(role="user", content="问题")],
            refs,
            "key",
            cacheable,
            intent,
            False,
        ),
    )
    monkeypatch.setattr(chat_service, "call_deepseek", lambda messages, *a, **k: "原回答")
    monkeypatch.setattr(chat_service, "add_user_message", lambda *a, **k: None)
    saved: dict = {}
    monkeypatch.setattr(
        chat_service,
        "add_assitant_message",
        lambda user, sess, content, references=None: saved.update(content=content),
    )
    monkeypatch.setattr(chat_service, "VERIFIER_ENABLED", True)
    return saved


def test_pass_keeps_answer(monkeypatch, refs):
    saved = _stub_context(monkeypatch, refs)
    calls = {"n": 0}
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: calls.update(n=calls["n"] + 1)
        or VerifierResult(ok=True, verdict="pass"),
    )

    result = chat_service.execute_rag_pipeline("问题", "s1", [], "u1")

    assert calls["n"] == 1
    assert result["answer"] == "原回答"
    assert result["ungrounded"] is False
    assert saved["content"] == "原回答"


def test_revise_replaces_answer_and_skips_cache(monkeypatch, refs):
    saved = _stub_context(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=True, verdict="revise", unsupported=["剂量"]),
    )
    monkeypatch.setattr(
        chat_service.verifier,
        "revise",
        lambda q, a, r, u: "修正后的回答",
    )

    result = chat_service.execute_rag_pipeline("问题", "s1", [], "u1")

    assert result["answer"] == "修正后的回答"
    assert result["ungrounded"] is False
    assert saved["content"] == "修正后的回答"
    assert chat_service.answer_cache.get("key") is None


def test_refuse_replaces_answer_and_marks_ungrounded(monkeypatch, refs):
    saved = _stub_context(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(
            ok=True, verdict="refuse", unsupported=["a", "b", "c"]
        ),
    )

    result = chat_service.execute_rag_pipeline("问题", "s1", [], "u1")

    assert result["answer"] == REFUSAL_TEXT
    assert result["ungrounded"] is True
    assert saved["content"] == REFUSAL_TEXT


def test_verifier_failure_keeps_answer(monkeypatch, refs):
    _stub_context(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=False),
    )

    result = chat_service.execute_rag_pipeline("问题", "s1", [], "u1")

    assert result["answer"] == "原回答"
    assert result["ungrounded"] is False


def test_disabled_skips_verifier(monkeypatch, refs):
    _stub_context(monkeypatch, refs)
    monkeypatch.setattr(chat_service, "VERIFIER_ENABLED", False)

    def bomb(*args, **kwargs):
        raise AssertionError("开关关闭时不应该调用校验")

    monkeypatch.setattr(chat_service.verifier, "check", bomb)

    assert chat_service.execute_rag_pipeline("问题", "s1", [], "u1")["answer"] == "原回答"


def test_no_references_skips_verifier(monkeypatch):
    _stub_context(monkeypatch, [])

    def bomb(*args, **kwargs):
        raise AssertionError("无证据不该校验")

    monkeypatch.setattr(chat_service.verifier, "check", bomb)

    assert chat_service.execute_rag_pipeline("问题", "s1", [], "u1")["answer"] == "原回答"


# ---------- 流式 ----------

class _FakeRequest:
    pass


def _stub_stream(monkeypatch, refs):
    saved: dict = {}

    async def fake_stream(messages, request, options=None):
        yield "流式回答"

    async def no_watch(request, abort, interval=0.25):
        return

    monkeypatch.setattr(chat_service, "get_rag_context", lambda *a: (
        [ChatMessage(role="user", content="问题")], refs, "key", False, "illness", False
    ))
    monkeypatch.setattr(chat_service, "generate_stream_with_interrupt_and_fallback", fake_stream)
    monkeypatch.setattr(chat_service, "_watch_disconnect", no_watch)
    monkeypatch.setattr(chat_service, "add_user_message", lambda *a, **k: None)
    monkeypatch.setattr(
        chat_service,
        "add_assitant_message",
        lambda user, sess, content, references=None: saved.update(content=content),
    )
    monkeypatch.setattr(chat_service, "VERIFIER_ENABLED", True)
    return saved


def _collect(events):
    async def run():
        return [event async for event in events]

    return asyncio.run(run())


def _event_names(events):
    return [event.split("\n", 1)[0].removeprefix("event: ") for event in events]


def test_stream_appends_correction_before_done(monkeypatch, refs):
    saved = _stub_stream(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=True, verdict="revise", unsupported=["剂量"]),
    )
    monkeypatch.setattr(
        chat_service.verifier,
        "supplement",
        lambda q, a, r, u: "原回答中的剂量缺少资料支持，请遵医嘱。",
    )

    events = _collect(chat_service.execute_rag_stream("问题", "s1", [], _FakeRequest(), "u1"))

    assert _event_names(events) == ["references", "token", "correction", "done"]
    payload = json.loads(events[2].split("data: ", 1)[1])
    assert payload["kind"] == "supplement"
    assert "遵医嘱" in payload["text"]
    # 落库要带上补充，刷新后不丢
    assert "【补充说明】" in saved["content"]
    assert "遵医嘱" in saved["content"]


def test_stream_emits_tool_status(monkeypatch, refs):
    """检索线程发出的 status 要在 references 之前作为 SSE 事件送出去。"""
    _stub_stream(monkeypatch, refs)
    monkeypatch.setattr(chat_service, "VERIFIER_ENABLED", False)

    def fake_context(*args):
        # execute_rag_stream 的第 7 个位置参数是 emit_status
        args[6]("正在查询天气…")
        return (
            [ChatMessage(role="user", content="问题")],
            refs,
            "key",
            False,
            "illness",
            False,
        )

    monkeypatch.setattr(chat_service, "get_rag_context", fake_context)

    events = _collect(chat_service.execute_rag_stream("问题", "s1", [], _FakeRequest(), "u1"))

    assert _event_names(events)[0] == "status"
    payload = json.loads(events[0].split("data: ", 1)[1])
    assert payload["stage"] == "正在查询天气…"
    assert "references" in _event_names(events)


def test_stream_refusal_correction(monkeypatch, refs):
    _stub_stream(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=True, verdict="refuse", unsupported=["a", "b", "c"]),
    )

    events = _collect(chat_service.execute_rag_stream("问题", "s1", [], _FakeRequest(), "u1"))

    payload = json.loads(events[2].split("data: ", 1)[1])
    assert payload["kind"] == "refusal"
    assert payload["text"] == REFUSAL_TEXT


def test_stream_pass_has_no_correction(monkeypatch, refs):
    _stub_stream(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=True, verdict="pass"),
    )

    events = _collect(chat_service.execute_rag_stream("问题", "s1", [], _FakeRequest(), "u1"))

    assert _event_names(events) == ["references", "token", "done"]


def test_stream_verifier_failure_has_no_correction(monkeypatch, refs):
    _stub_stream(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=False),
    )

    events = _collect(chat_service.execute_rag_stream("问题", "s1", [], _FakeRequest(), "u1"))

    assert _event_names(events) == ["references", "token", "done"]


# ---------- 可观测 ----------

def _spans(name):
    from app.core import tracer

    conn = tracer.connect()
    try:
        return [
            json.loads(row["attrs"] or "{}")
            for row in conn.execute(
                "SELECT attrs FROM trace_span WHERE name = ? ORDER BY id", (name,)
            )
        ]
    finally:
        conn.close()


def test_verifier_writes_span(monkeypatch, refs):
    from app.core import tracer

    _stub_context(monkeypatch, refs)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=True, verdict="revise", unsupported=["剂量"]),
    )
    monkeypatch.setattr(chat_service.verifier, "revise", lambda *a: "修正后")

    token = tracer.trace_id_var.set("trace-verify")
    try:
        chat_service.execute_rag_pipeline("问题", "s1", [], "u1")
    finally:
        tracer.trace_id_var.reset(token)

    attrs = _spans("verify:grounding")[0]
    assert attrs["trigger"] == "intent"
    assert attrs["verdict"] == "revise"
    assert attrs["unsupported"] == 1
    assert attrs["ok"] is True


def test_skipped_verifier_still_writes_span(monkeypatch, refs):
    from app.core import tracer

    _stub_context(monkeypatch, refs)
    monkeypatch.setattr(chat_service, "VERIFIER_ENABLED", False)

    token = tracer.trace_id_var.set("trace-skip")
    try:
        chat_service.execute_rag_pipeline("问题", "s1", [], "u1")
    finally:
        tracer.trace_id_var.reset(token)

    attrs = _spans("verify:grounding")[0]
    assert attrs["trigger"] == "disabled"
    assert attrs["skipped"] is True


def test_generation_uses_configured_temperature(monkeypatch, refs):
    _stub_context(monkeypatch, refs)
    seen: dict = {}

    def fake_deepseek(messages, options):
        seen["temperature"] = options.temperature
        return "原回答"

    monkeypatch.setattr(chat_service, "call_deepseek", fake_deepseek)
    monkeypatch.setattr(
        chat_service.verifier,
        "check",
        lambda q, a, r: VerifierResult(ok=True, verdict="pass"),
    )

    chat_service.execute_rag_pipeline("问题", "s1", [], "u1")

    assert seen["temperature"] == chat_service.CHAT_TEMPERATURE
