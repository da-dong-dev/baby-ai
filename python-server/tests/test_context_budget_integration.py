"""接入层：超预算时摘要、摘要失败降级、摘要进 System Prompt。"""
from types import SimpleNamespace

from app.services import chat_service


def _long_history(count: int = 10) -> list[dict]:
    return [
        {
            "id": i,
            "role": "user" if i % 2 else "assistant",
            "content": f"第{i}轮：宝宝最近的情况。" + "旧" * 1000,
        }
        for i in range(1, count + 1)
    ]


def _patch_storage(monkeypatch, history, summary=(0, ""), saved=None):
    monkeypatch.setattr(chat_service, "get_context_messages", lambda *a: history)
    monkeypatch.setattr(chat_service, "get_summary", lambda *a: summary)
    if saved is not None:
        monkeypatch.setattr(
            chat_service,
            "save_summary",
            lambda user, sess, up_to_id, text: saved.update(
                {"up_to_id": up_to_id, "summary": text}
            ),
        )


def test_over_budget_keeps_recent_and_summarizes_old(monkeypatch):
    saved: dict = {}
    _patch_storage(monkeypatch, _long_history(), saved=saved)
    monkeypatch.setattr(
        chat_service, "summarize", lambda existing, dropped: "宝宝 8 个月，夜间咳嗽"
    )

    history, summary = chat_service._prepare_context("u1", "s1", [])

    assert [m["id"] for m in history] == [8, 9, 10]
    assert summary == "宝宝 8 个月，夜间咳嗽"
    assert saved == {"up_to_id": 7, "summary": "宝宝 8 个月，夜间咳嗽"}


def test_summary_failure_keeps_old_summary(monkeypatch):
    saved: dict = {}
    _patch_storage(monkeypatch, _long_history(), summary=(3, "旧摘要"), saved=saved)
    monkeypatch.setattr(chat_service, "summarize", lambda existing, dropped: None)

    history, summary = chat_service._prepare_context("u1", "s1", [])

    assert summary == "旧摘要"
    assert saved == {}                      # 没写库
    assert history                         # 本轮照常有历史可用


def test_existing_summary_is_skipped_and_reused(monkeypatch):
    saved: dict = {}
    _patch_storage(monkeypatch, _long_history(5), summary=(3, "前三条的摘要"), saved=saved)

    history, summary = chat_service._prepare_context("u1", "s1", [])

    assert [m["id"] for m in history] == [4, 5]
    assert summary == "前三条的摘要"


def test_falls_back_to_client_history_without_server_rows(monkeypatch):
    _patch_storage(monkeypatch, [])

    history, summary = chat_service._prepare_context(
        "u1", "s1", [{"role": "user", "content": "你好"}]
    )

    assert history == [{"role": "user", "content": "你好"}]
    assert summary == ""


def test_summary_is_injected_into_system_prompt():
    messages = chat_service._build_messages(
        "那要怎么办",
        [],
        [{"role": "user", "content": "宝宝 8 个月"}],
        SimpleNamespace(prompt="你是育儿助手"),
        summary="宝宝 8 个月，对牛奶蛋白过敏",
    )

    assert messages[0].role == "system"
    assert "【对话摘要（更早的内容）】" in messages[0].content
    assert "牛奶蛋白过敏" in messages[0].content
    assert [m.role for m in messages[1:]] == ["user", "user"]


def test_save_summary_failure_does_not_break_turn(monkeypatch):
    """落库失败只降级成本轮内存摘要，不能让整轮对话 500。"""
    import sqlite3

    _patch_storage(monkeypatch, _long_history())
    monkeypatch.setattr(chat_service, "summarize", lambda existing, batch: "内存里的新摘要")

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(chat_service, "save_summary", broken)

    history, summary = chat_service._prepare_context("u1", "s1", [])

    assert summary == "内存里的新摘要"
    assert history
