"""生成前语义闸：覆盖判断、失败 fail-open、无资料。"""
from types import SimpleNamespace

from app.services.pipeline import evidence_gate


def _patch(monkeypatch, content=None, error=None):
    def fake(**kwargs):
        if error:
            raise error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )

    monkeypatch.setattr("app.services.llm.create_completion", fake)


REFS = [SimpleNamespace(text="腋温 38.5℃ 以上可考虑退烧药。")]


def test_coverage_true(monkeypatch):
    _patch(monkeypatch, '{"covered": true, "missing": [], "reason": "有阈值"}')
    result = evidence_gate.check_coverage("38.5 度怎么办", REFS)
    assert result.ok is True
    assert result.covered is True


def test_coverage_false(monkeypatch):
    _patch(monkeypatch, '{"covered": false, "missing": ["冷藏时长"], "reason": "缺数字"}')
    result = evidence_gate.check_coverage("母乳能存多久", REFS)
    assert result.ok is True
    assert result.covered is False
    assert result.missing == ["冷藏时长"]


def test_gate_failure_is_fail_open(monkeypatch):
    _patch(monkeypatch, error=TimeoutError("timeout"))
    result = evidence_gate.check_coverage("问题", REFS)
    assert result.ok is False
    assert result.covered is False
    # 异常类型要留在结果里：否则「闸超时」和「真的不覆盖」在 trace 里长得一样
    assert result.error == "TimeoutError"


def test_invalid_json_is_fail_open(monkeypatch):
    _patch(monkeypatch, "not json")
    result = evidence_gate.check_coverage("问题", REFS)
    assert result.ok is False
    assert result.error == "NoJSON"


def test_fenced_json_is_parsed(monkeypatch):
    """模型偶尔裹 ```json 或加一句解释，不能因此被当成「闸失败」。"""
    _patch(
        monkeypatch,
        '```json\n{"covered": true, "missing": [], "reason": "有阈值"}\n```',
    )
    result = evidence_gate.check_coverage("38.5 度怎么办", REFS)
    assert result.ok is True
    assert result.covered is True
    assert result.error == ""


def test_no_references(monkeypatch):
    result = evidence_gate.check_coverage("问题", [])
    assert result.ok is False
    assert result.covered is False
