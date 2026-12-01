"""上下文预算与摘要：挑最近、丢最老、攒够才摘要、失败不阻断。"""
from types import SimpleNamespace

import pytest

from app.services.pipeline import history_budget as hb


@pytest.fixture(autouse=True)
def _reset_cooldown(monkeypatch):
    """失败冷却会跨测试泄漏，每个用例前清零。"""
    monkeypatch.setattr(hb, "_summary_blocked_until", 0.0)


def _msg(mid: int, content: str, role: str = "user") -> dict:
    return {"id": mid, "role": role, "content": content}


def test_estimate_tokens_counts_chinese_and_english():
    assert hb.estimate_tokens("宝宝发烧") == 5   # 4 个汉字 + 1 起点
    assert hb.estimate_tokens("hello world") == 4  # 11 字符 / 4 ≈ 3 + 1
    assert hb.estimate_tokens("") == 0


def test_plan_keeps_everything_under_budget():
    messages = [_msg(1, "你好"), _msg(2, "在吗", "assistant")]

    plan = hb.plan_history(messages, budget=1000)

    assert [m["id"] for m in plan.messages] == [1, 2]
    assert plan.dropped == []
    assert plan.should_summarize is False


def test_plan_drops_oldest_when_over_budget():
    messages = [_msg(i, "旧" * 100) for i in range(1, 11)]   # 每条约 104 token

    plan = hb.plan_history(messages, budget=320)

    assert [m["id"] for m in plan.messages] == [8, 9, 10]
    assert [m["id"] for m in plan.dropped] == [1, 2, 3, 4, 5, 6, 7]
    assert plan.should_summarize is True
    assert plan.cover_id == 7
    assert plan.used_tokens <= 320


def test_messages_covered_by_summary_are_skipped():
    messages = [_msg(i, "内容") for i in range(1, 6)]

    plan = hb.plan_history(messages, up_to_id=3, budget=1000)

    assert [m["id"] for m in plan.messages] == [4, 5]
    assert plan.dropped == []


def test_small_drop_does_not_trigger_summary():
    messages = [_msg(1, "很久以前"), _msg(2, "更近"), _msg(3, "最近")]
    # 预算只够最后两条，丢了 1 条 —— 没到阈值，不为此花一次 LLM
    plan = hb.plan_history(messages, budget=12)

    assert plan.dropped and plan.should_summarize is False


def test_fit_messages_handles_objects_without_ids():
    class Entry:
        def __init__(self, content):
            self.content = content
            self.role = "user"

    entries = [Entry("a" * 100) for _ in range(5)]

    kept = hb.fit_messages(entries, budget=120)

    assert len(kept) >= 1
    assert all(item is entries[-1] or isinstance(item, Entry) for item in kept)


def test_summarize_success(monkeypatch):
    def fake_create(**kwargs):
        assert kwargs["temperature"] == 0
        assert kwargs["timeout"] == hb.SUMMARY_TIMEOUT
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=" 宝宝 8 个月，对牛奶蛋白过敏 "))]
        )

    monkeypatch.setattr("app.services.llm.create_completion", fake_create)

    summary = hb.summarize("", [_msg(1, "宝宝多大"), _msg(2, "8个月", "assistant")])

    assert summary == "宝宝 8 个月，对牛奶蛋白过敏"


def test_summarize_failure_returns_none(monkeypatch):
    def boom(**kwargs):
        raise TimeoutError("summary timeout")

    monkeypatch.setattr("app.services.llm.create_completion", boom)

    assert hb.summarize("", [_msg(1, "内容")]) is None


def test_summarize_empty_returns_none(monkeypatch):
    monkeypatch.setattr(
        "app.services.llm.create_completion",
        lambda **kwargs: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="  "))]
        ),
    )

    assert hb.summarize("", [_msg(1, "内容")]) is None


def test_summary_failure_opens_cooldown(monkeypatch):
    def boom(**kwargs):
        raise TimeoutError("summary timeout")

    monkeypatch.setattr("app.services.llm.create_completion", boom)
    called: list = []
    monkeypatch.setattr(
        "app.services.llm.create_completion",
        lambda **kwargs: called.append(1) or boom(**kwargs),
    )

    assert hb.summarize("", [_msg(1, "内容")]) is None
    assert hb._summary_allowed() is False

    # 冷却期内不再发请求
    assert hb.summarize("", [_msg(1, "内容")]) is None
    assert len(called) == 1


def test_summary_batch_is_capped():
    """积压很多时只摘最老一批，cover_id 不越过这一批。"""
    messages = [_msg(i, "旧" * 100) for i in range(1, 41)]

    plan = hb.plan_history(messages, budget=100)

    assert plan.dropped and len(plan.dropped) == 39
    assert [m["id"] for m in plan.summary_batch] == list(
        range(1, hb.SUMMARY_MAX_MESSAGES + 1)
    )
    assert plan.cover_id == hb.SUMMARY_MAX_MESSAGES


def test_budget_exact_boundary():
    """恰好等于预算是保留，多 1 token 才丢。"""
    messages = [_msg(1, "abcd"), _msg(2, "abcd")]   # 每条 6 token

    assert [m["id"] for m in hb.plan_history(messages, budget=12).messages] == [1, 2]
    plan = hb.plan_history(messages, budget=11)
    assert [m["id"] for m in plan.messages] == [2]
    assert [m["id"] for m in plan.dropped] == [1]


def test_summary_prompt_includes_existing_summary(monkeypatch):
    seen: dict = {}

    def fake_create(**kwargs):
        seen["prompt"] = kwargs["messages"][1]["content"]
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="合并后的摘要"))]
        )

    monkeypatch.setattr("app.services.llm.create_completion", fake_create)

    hb.summarize("宝宝 8 个月，牛奶蛋白过敏", [_msg(1, "最近又起湿疹")])

    assert "已有摘要" in seen["prompt"]
    assert "牛奶蛋白过敏" in seen["prompt"]
    assert "最近又起湿疹" in seen["prompt"]
