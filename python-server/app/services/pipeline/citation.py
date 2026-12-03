"""引用强制：确定性提取 + 范围校验 + 强证据判定。

不调第二个 LLM：只回答「回答里有没有合法引用」，不判断引用是否真的支持结论。
强证据场景才启用，避免「检索到无关文档却强迫引用」。
"""
import re
from typing import Any

CITATION_RE = re.compile(r"\[(\d{1,2})\]")

REFUSAL_HINTS = (
    "资料不足",
    "资料中没有",
    "无法回答",
    "暂时没有查到",
    "建议就医",
    "建议咨询",
    "建议先咨询",
)

CITATION_REFUSAL_TEXT = (
    "现有资料不足以支持这个回答，建议补充更具体的信息，或咨询儿科医生。"
)


def extract_citations(answer: str) -> set[int]:
    """提取回答里的 [1] / [12] 编号。"""
    return {int(match) for match in CITATION_RE.findall(answer or "")}


def has_valid_citation(answer: str, n_refs: int) -> bool:
    """至少有一个引用编号落在 [1, n_refs] 内。"""
    return any(1 <= index <= n_refs for index in extract_citations(answer))


def is_refusal(answer: str) -> bool:
    """拒答文案允许不带引用。"""
    text = answer or ""
    return any(hint in text for hint in REFUSAL_HINTS)


def _score(reference: Any) -> float | None:
    value = reference.get("score") if isinstance(reference, dict) else getattr(reference, "score", None)
    return float(value) if value is not None else None


def should_enforce(references: list, threshold: float) -> bool:
    """有分数的引用里，最高分达到阈值才要求引用。

    文件引用（score=None）不参与；只有文件引用时不触发。
    """
    scores = [score for ref in references if (score := _score(ref)) is not None]
    return bool(scores) and max(scores) >= threshold


def citation_instruction(n_refs: int) -> str:
    """给 prompt 的引用规则（资料已按 [1]...[n] 编号）。"""
    return f"""
【引用规则（必须遵守）】
1. 每个事实性结论后面必须标注来源编号，例如「38.5℃ 以上可考虑退烧药[2]」；
2. 只能使用资料中的数字、剂量、阈值、月龄；资料没有的具体数字不要写；
3. 不要引用不存在的编号，编号范围是 [1] 到 [{n_refs}]；
4. 资料不足以回答时，明确说「资料不足」，不要编造。
"""
