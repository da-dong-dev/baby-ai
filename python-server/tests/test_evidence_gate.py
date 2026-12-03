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


def test_invalid_json_is_fail_open(monkeypatch):
    _patch(monkeypatch, "not json")
    result = evidence_gate.check_coverage("问题", REFS)
    assert result.ok is False


def test_no_references(monkeypatch):
    result = evidence_gate.check_coverage("问题", [])
    assert result.ok is False
    assert result.covered is False
