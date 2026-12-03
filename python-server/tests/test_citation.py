"""引用工具：提取、范围、拒答豁免、强证据判定。"""
from app.models.chat import Reference
from app.services.pipeline import citation


def test_extract_and_validate():
    assert citation.extract_citations("结论[1]，补充[2][2]") == {1, 2}
    assert citation.has_valid_citation("结论[1]", 2) is True
    assert citation.has_valid_citation("结论[3]", 2) is False
    assert citation.has_valid_citation("没有引用", 2) is False


def test_refusal_is_exempt():
    assert citation.is_refusal("资料不足，建议咨询儿科医生") is True
    assert citation.is_refusal("可以物理降温[1]") is False


def test_should_enforce_only_with_scored_evidence():
    strong = [Reference(id="1", text="x", score=0.9)]
    weak = [Reference(id="1", text="x", score=0.05)]
    file_ref = [Reference(id="f", text="x", score=None)]

    assert citation.should_enforce(strong, 0.1) is True
    assert citation.should_enforce(weak, 0.1) is False
    assert citation.should_enforce(file_ref, 0.1) is False
    assert citation.should_enforce([], 0.1) is False
