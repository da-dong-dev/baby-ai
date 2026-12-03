"""审查 Agent：JSON 解析、失败降级、触发策略、重写/补充。"""
from types import SimpleNamespace

import pytest

from app.services.agents import verifier


def _completion(content: str, finish_reason: str = "stop"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
                finish_reason=finish_reason,
            )
        ]
    )


def _patch_llm(
    monkeypatch,
    content: str | None = None,
    error: Exception | None = None,
    finish_reason: str = "stop",
):
    seen: dict = {}

    def fake(**kwargs):
        seen["kwargs"] = kwargs
        if error:
            raise error
        return _completion(content or "", finish_reason)

    monkeypatch.setattr("app.services.llm.create_completion", fake)
    return seen


REFS = [
    {"id": "d1", "text": "腋温 38.5℃ 以上可考虑使用退烧药。", "score": 0.96},
    {"id": "d2", "text": "3 月龄以下发热应立即就医。", "score": 0.41},
]


# ---------- should_verify ----------

def test_trigger_disabled():
    assert verifier.should_verify(
        enabled=False, intent="illness", references=REFS, answer="x" * 300
    ) == (False, "disabled")


def test_trigger_needs_references():
    assert verifier.should_verify(
        enabled=True, intent="illness", references=[], answer="答案"
    ) == (False, "no_references")


def test_trigger_high_risk_intent():
    assert verifier.should_verify(
        enabled=True, intent="illness", references=REFS, answer="短答案"
    ) == (True, "intent")


def test_trigger_low_score_without_high_risk_intent():
    weak = [{"id": "d1", "text": "泛泛的育儿建议", "score": 0.12}]
    assert verifier.should_verify(
        enabled=True, intent="general", references=weak, answer="短答案"
    ) == (True, "low_score")


def test_trigger_long_answer():
    assert verifier.should_verify(
        enabled=True, intent="general", references=REFS, answer="字" * 201
    ) == (True, "long_answer")


def test_trigger_low_risk_skips():
    assert verifier.should_verify(
        enabled=True, intent="general", references=REFS, answer="短答案"
    ) == (False, "low_risk")


def test_file_references_without_score_do_not_trigger_low_score():
    refs = [{"id": "f1", "text": "文件内容"}]
    assert verifier.should_verify(
        enabled=True, intent="file_qa", references=refs, answer="短答案"
    ) == (False, "low_risk")


# ---------- check ----------

def test_check_parses_json(monkeypatch):
    seen = _patch_llm(
        monkeypatch,
        '{"supported": ["38.5℃ 可用退烧药"], "unsupported": ["布洛芬 10mg/kg"], "verdict": "revise"}',
    )

    result = verifier.check("宝宝发烧怎么办", "可以吃布洛芬 10mg/kg", REFS)

    assert result.ok is True
    assert result.verdict == "revise"
    assert result.unsupported == ["布洛芬 10mg/kg"]
    assert "38.5℃ 以上" in seen["kwargs"]["messages"][1]["content"]


def test_check_tolerates_code_fence(monkeypatch):
    _patch_llm(
        monkeypatch,
        '```json\n{"supported": [], "unsupported": [], "verdict": "pass"}\n```',
    )

    assert verifier.check("问题", "回答", REFS).verdict == "pass"


def test_check_unsupported_overrides_pass(monkeypatch):
    _patch_llm(
        monkeypatch,
        '{"supported": [], "unsupported": ["错误结论"], "verdict": "pass"}',
    )

    assert verifier.check("问题", "回答", REFS).verdict == "revise"


def test_check_many_unsupported_becomes_refuse(monkeypatch):
    _patch_llm(
        monkeypatch,
        '{"supported": [], "unsupported": ["a", "b", "c"], "verdict": "revise"}',
    )

    assert verifier.check("问题", "回答", REFS).verdict == "refuse"


def test_check_invalid_json_fails_open(monkeypatch):
    _patch_llm(monkeypatch, "我觉得没问题")

    result = verifier.check("问题", "回答", REFS)

    assert result.ok is False
    assert result.verdict == "pass"


def test_check_timeout_fails_open(monkeypatch):
    _patch_llm(monkeypatch, error=TimeoutError("timeout"))

    result = verifier.check("问题", "回答", REFS)

    assert result.ok is False
    assert result.verdict == "pass"


def test_check_uses_zero_temperature_and_timeout(monkeypatch):
    seen = _patch_llm(
        monkeypatch, '{"supported": [], "unsupported": [], "verdict": "pass"}'
    )

    verifier.check("问题", "回答", REFS)

    assert seen["kwargs"]["temperature"] == 0
    assert seen["kwargs"]["timeout"] == verifier.VERIFIER_TIMEOUT


# ---------- revise / supplement ----------

def test_revise_returns_text(monkeypatch):
    seen = _patch_llm(monkeypatch, "重写后的回答")

    text = verifier.revise("问题", "原回答", REFS, ["缺证据的结论"])

    assert text == "重写后的回答"
    assert "缺证据的结论" in seen["kwargs"]["messages"][1]["content"]


def test_revise_failure_returns_none(monkeypatch):
    _patch_llm(monkeypatch, error=TimeoutError("timeout"))

    assert verifier.revise("问题", "原回答", REFS, ["x"]) is None


def test_supplement_strips_code_fence(monkeypatch):
    _patch_llm(monkeypatch, "```\n请以医生意见为准。\n```")

    assert verifier.supplement("问题", "回答", REFS, ["x"]) == "请以医生意见为准。"


def test_supplement_empty_returns_none(monkeypatch):
    _patch_llm(monkeypatch, "   ")

    assert verifier.supplement("问题", "回答", REFS, ["x"]) is None


def test_check_empty_content_reports_finish_reason(monkeypatch):
    """推理模型把预算吃光时 content 为空；必须能看出是 length，而不是静默通过。"""
    seen = _patch_llm(monkeypatch, "", finish_reason="length")

    result = verifier.check("问题", "回答", REFS)

    assert result.ok is False
    assert result.finish_reason == "length"
    assert seen["kwargs"]["max_tokens"] == verifier.VERIFIER_MAX_TOKENS


def test_verifier_token_budget_is_large_enough_for_reasoning():
    # 低于 4096 时推理模型的思维链会把 content 吃空（见 reasoning-model-budget.md）
    assert verifier.VERIFIER_MAX_TOKENS >= 4096


def test_model_refuse_does_not_override_small_unsupported_count(monkeypatch):
    """模型把 2 条证据缺失判 refuse，也不能整段拒答；按条数应为 revise。"""
    _patch_llm(
        monkeypatch,
        '{"supported": [], "unsupported": ["剂量", "频次"], "verdict": "refuse"}',
    )

    assert verifier.check("问题", "回答", REFS).verdict == "revise"
