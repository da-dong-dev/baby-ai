"""非流式引用强制：有效引用、重生成、拒答、跳过。"""
from types import SimpleNamespace

import pytest

from app.models.chat import ChatMessage, Reference
from app.services import chat_service
from app.services.pipeline.citation import CITATION_REFUSAL_TEXT


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    chat_service.answer_cache.clear()
    monkeypatch.setattr(chat_service, "CITATION_ENFORCEMENT_ENABLED", True)
    yield
    chat_service.answer_cache.clear()


def _setup(monkeypatch, *, score=0.9):
    refs = [Reference(id="d1", text="腋温 38.5℃ 以上可考虑退烧药", score=score)]
    monkeypatch.setattr(
        chat_service,
        "get_rag_context",
        lambda *a, **k: (
            [ChatMessage(role="user", content="问题")],
            refs,
            "key",
            False,
            "general",
            score >= 0.1,
        ),
    )
    saved: dict = {}
    monkeypatch.setattr(chat_service, "add_user_message", lambda *a, **k: None)
    monkeypatch.setattr(
        chat_service, "add_assitant_message",
        lambda user, sess, content, references=None: saved.update(content=content),
    )
    return saved


def _patch_answers(monkeypatch, answers):
    calls = {"n": 0}

    def fake(messages, options=None):
        value = answers[min(calls["n"], len(answers) - 1)]
        calls["n"] += 1
        return value

    monkeypatch.setattr(chat_service, "call_deepseek", fake)
    return calls


def test_valid_citation_keeps_answer(monkeypatch):
    saved = _setup(monkeypatch)
    calls = _patch_answers(monkeypatch, ["38.5℃ 以上可考虑退烧药[1]"])

    result = chat_service.execute_rag_pipeline("问题", "s", [], "u")

    assert result["answer"].endswith("[1]")
    assert result["ungrounded"] is False
    assert calls["n"] == 1
    assert saved["content"] == result["answer"]


def test_missing_citation_regenerates_once(monkeypatch):
    _setup(monkeypatch)
    calls = _patch_answers(monkeypatch, ["可以物理降温", "38.5℃ 以上可考虑退烧药[1]"])

    result = chat_service.execute_rag_pipeline("问题", "s", [], "u")

    assert result["answer"] == "38.5℃ 以上可考虑退烧药[1]"
    assert calls["n"] == 2


def test_missing_citation_twice_refuses(monkeypatch):
    _setup(monkeypatch)
    calls = _patch_answers(monkeypatch, ["可以物理降温", "可以多喝水"])

    result = chat_service.execute_rag_pipeline("问题", "s", [], "u")

    assert result["answer"] == CITATION_REFUSAL_TEXT
    assert result["ungrounded"] is True
    assert calls["n"] == 2


def test_refusal_answer_is_exempt(monkeypatch):
    _setup(monkeypatch)
    calls = _patch_answers(monkeypatch, ["资料不足，建议咨询儿科医生"])

    result = chat_service.execute_rag_pipeline("问题", "s", [], "u")

    assert result["ungrounded"] is False
    assert calls["n"] == 1


def test_weak_evidence_skips_enforcement(monkeypatch):
    _setup(monkeypatch, score=0.05)
    calls = _patch_answers(monkeypatch, ["可以物理降温"])

    result = chat_service.execute_rag_pipeline("问题", "s", [], "u")

    assert result["answer"] == "可以物理降温"
    assert calls["n"] == 1


def test_switch_disabled_skips(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(chat_service, "CITATION_ENFORCEMENT_ENABLED", False)
    calls = _patch_answers(monkeypatch, ["可以物理降温"])

    result = chat_service.execute_rag_pipeline("问题", "s", [], "u")

    assert result["answer"] == "可以物理降温"
    assert calls["n"] == 1
