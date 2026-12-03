"""答案审查：检查回答里的结论有没有检索证据支持。

## 为什么需要

相关性门控只挡「知识库里没相关内容」，挡不住「有证据但回答加料」：
证据说「38.5℃ 以上可考虑退烧药」，回答却写出具体剂量、月龄限制，
这些细节证据里根本没有。v3 盲测 correctness 0.983、faithfulness 0.244
就是这种偏差的直接体现。

## 职责边界

- **只做归因判断**：回答里的每条事实性结论，证据支不支持；
- **不判断医学对错**：医学正确性由人工审查/评测负责，这里只问「有没有依据」；
- **失败按通过处理**：verifier 是增强项，不能因为它挂了让整轮回答失败。

## 输出

```
VerifierResult(ok, verdict, supported[], unsupported[])
verdict: pass | revise | refuse
```

- `pass`：没有被质疑的结论
- `revise`：少量结论缺证据，重写一次
- `refuse`：关键结论缺证据，改为拒答/就医提示
"""
import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from app.core.config import (
    VERIFIER_LONG_ANSWER_CHARS,
    VERIFIER_LOW_SCORE,
    VERIFIER_MAX_UNSUPPORTED,
    VERIFIER_MAX_TOKENS,
    VERIFIER_MODEL,
    VERIFIER_SUPPLEMENT_MAX_TOKENS,
    VERIFIER_TIMEOUT,
)
from app.utils.logger import logger

# 这些意图出错代价高，有证据就值得校验一次
HIGH_RISK_INTENTS = frozenset({"illness", "emergency", "vaccine"})

# 证据/回答的输入截断：verifier 要的是「这条结论有没有依据」，不是原文
EVIDENCE_MAX_CHARS = 500
EVIDENCE_MAX_ITEMS = 5
ANSWER_MAX_CHARS = 2000

REFUSAL_TEXT = (
    "这条回答里有些关键结论在现有资料中找不到依据，为避免误导，"
    "建议先咨询儿科医生或线下就诊，不要仅凭本条回答处理。"
)

VERIFY_SYSTEM = """你是回答质检员。只检查「回答」里的事实性、安全关键断言是否有「证据」支持。

规则：
1. 只检查这几类断言：具体剂量、温度/月龄/时长阈值、禁忌、急救处置、疾病诊断结论；
2. **不要**把通用护理建议（物理降温、补水、休息、观察精神、及时就医）当成待检查结论——
   证据没提到它们，不等于它们没有依据；
3. unsupported 只用于两种情况：
   a) 证据与回答**明确矛盾**；
   b) 回答给出了证据中**没有的具体数字/剂量/阈值/月龄/禁忌**；
4. 只判断证据是否支持，**不判断医学对错，也不补充新的医学建议**；
5. 寒暄、安抚、就医提醒不算结论，不需要判断；
6. 只输出严格 JSON，不要 Markdown 代码块、不要解释。

输出格式：
{"supported": ["结论1"], "unsupported": ["结论2"], "verdict": "pass|revise|refuse"}

verdict 规则：
- unsupported 为空 -> pass
- unsupported 1~2 条 -> revise
- unsupported >= 3 条，或关键安全结论（剂量/禁忌/急救）无证据或与证据矛盾 -> refuse"""

REVISE_SYSTEM = """你是儿科回答编辑。根据证据重写这条回答。

要求：
1. 删除或改写所有证据不支持的结论；
2. 不得新增证据之外的具体剂量、阈值、月龄、禁忌；
3. 保留原有结构、就医提示和语气；
4. 直接输出完整回答，不要解释改了什么，不要说「根据证据」之类的元话。"""

SUPPLEMENT_SYSTEM = """你是儿科回答编辑。原回答已经发给用户了，无法撤回。

只输出一段补充说明（不超过 150 字）：
1. 指出原回答中哪些内容证据不足；
2. 给出有证据支持的修正或就医提醒；
3. 不要重复原回答，不要道歉，不要解释流程。"""


@dataclass(frozen=True)
class VerifierResult:
    ok: bool
    verdict: str = "pass"           # pass / revise / refuse
    supported: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    raw: str = ""
    finish_reason: str | None = None


def _reference_text(reference: Any) -> str:
    if isinstance(reference, dict):
        return str(reference.get("text") or "")
    return str(getattr(reference, "text", "") or "")


def _top_score(references: list) -> Optional[float]:
    """只取有分数的引用；文件引用没有分数，不参与低分触发。"""
    scores = []
    for reference in references:
        score = reference.get("score") if isinstance(reference, dict) else getattr(reference, "score", None)
        if score is not None:
            scores.append(float(score))
    return max(scores) if scores else None


def should_verify(
    *,
    enabled: bool,
    intent: str,
    references: list,
    answer: str,
    low_score: float = VERIFIER_LOW_SCORE,
    long_answer_chars: int = VERIFIER_LONG_ANSWER_CHARS,
) -> tuple[bool, str]:
    """是否值得校验，返回 (是否运行, 原因)。

    原因会写进 trace，排查时能回答「这轮为什么没跑校验」。
    """
    if not enabled:
        return False, "disabled"
    if not (answer or "").strip():
        return False, "empty_answer"
    if not references:
        return False, "no_references"
    if intent in HIGH_RISK_INTENTS:
        return True, "intent"
    top = _top_score(references)
    if top is not None and top < low_score:
        return True, "low_score"
    if len(answer) > long_answer_chars:
        return True, "long_answer"
    return False, "low_risk"


def _extract_json(text: str) -> Optional[dict]:
    """从模型输出里抠出第一个 JSON 对象；兼容 ```json 包裹和前后废话。"""
    if not text:
        return None
    start = text.find("{")
    if start < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start:])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _as_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _normalize(data: dict) -> tuple[list[str], list[str], str]:
    supported = _as_list(data.get("supported"))
    unsupported = _as_list(data.get("unsupported"))
    verdict = str(data.get("verdict") or "").strip().lower()
    # 条数以列表为准：模型可能嘴上说 pass/revise，却列出好几条 unsupported。
    # 「大量缺证据」一律升级为拒答，这是安全底线，不交给模型自由裁量。
    if not unsupported:
        verdict = "pass"
    elif len(unsupported) >= VERIFIER_MAX_UNSUPPORTED:
        verdict = "refuse"
    elif verdict not in {"revise", "refuse"}:
        verdict = "revise"
    return supported, unsupported, verdict


def _evidence_block(references: list) -> str:
    lines = []
    for index, reference in enumerate(references[:EVIDENCE_MAX_ITEMS], start=1):
        lines.append(f"[{index}] {_reference_text(reference)[:EVIDENCE_MAX_CHARS]}")
    return "\n".join(lines)


def check(question: str, answer: str, references: list) -> VerifierResult:
    """跑一次归因校验；任何失败都返回 `ok=False`（调用方按通过处理）。"""
    prompt = (
        f"## 用户问题\n{question}\n\n"
        f"## 证据\n{_evidence_block(references)}\n\n"
        f"## 回答\n{(answer or '')[:ANSWER_MAX_CHARS]}"
    )
    try:
        from app.services.llm import create_completion

        response = create_completion(
            model=VERIFIER_MODEL,
            messages=[
                {"role": "system", "content": VERIFY_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=VERIFIER_MAX_TOKENS,
            timeout=VERIFIER_TIMEOUT,
        )
        raw = (response.choices[0].message.content or "").strip()
        finish_reason = response.choices[0].finish_reason
    except Exception as exc:
        logger.warning("[审查] 校验调用失败，按通过处理: %s: %s", type(exc).__name__, exc)
        return VerifierResult(ok=False, raw="")

    if not raw:
        # 推理模型最常见的失败：思维链把 max_tokens 吃光，content 为空。
        # 必须把 finish_reason 打出来，否则只会看到「按通过处理」。
        logger.warning(
            "[审查] check 返回空内容，按通过处理 finish_reason=%s max_tokens=%s",
            finish_reason,
            VERIFIER_MAX_TOKENS,
        )
        return VerifierResult(ok=False, raw="", finish_reason=finish_reason)

    data = _extract_json(raw)
    if data is None:
        logger.warning(
            "[审查] 输出不是合法 JSON，按通过处理 finish_reason=%s raw=%r",
            finish_reason,
            raw[:200],
        )
        return VerifierResult(ok=False, raw=raw, finish_reason=finish_reason)

    supported, unsupported, verdict = _normalize(data)
    return VerifierResult(
        ok=True,
        verdict=verdict,
        supported=supported,
        unsupported=unsupported,
        raw=raw,
        finish_reason=finish_reason,
    )


def revise(
    question: str,
    answer: str,
    references: list,
    unsupported: list[str],
) -> Optional[str]:
    """按证据重写完整回答；失败返回 None。"""
    prompt = (
        f"## 用户问题\n{question}\n\n"
        f"## 证据\n{_evidence_block(references)}\n\n"
        f"## 原回答\n{(answer or '')[:ANSWER_MAX_CHARS]}\n\n"
        f"## 证据不足的结论\n" + "\n".join(f"- {item}" for item in unsupported[:10])
    )
    try:
        from app.services.llm import create_completion

        response = create_completion(
            model=VERIFIER_MODEL,
            messages=[
                {"role": "system", "content": REVISE_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=VERIFIER_MAX_TOKENS,
            timeout=VERIFIER_TIMEOUT,
        )
        text = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        logger.warning("[审查] 重写失败，保留原回答: %s: %s", type(exc).__name__, exc)
        return None
    return text or None


def supplement(
    question: str,
    answer: str,
    references: list,
    unsupported: list[str],
) -> Optional[str]:
    """流式场景：生成一段简短补充说明；失败返回 None。"""
    prompt = (
        f"## 用户问题\n{question}\n\n"
        f"## 证据\n{_evidence_block(references)}\n\n"
        f"## 已发给用户的回答\n{(answer or '')[:ANSWER_MAX_CHARS]}\n\n"
        f"## 证据不足的结论\n" + "\n".join(f"- {item}" for item in unsupported[:10])
    )
    try:
        from app.services.llm import create_completion

        response = create_completion(
            model=VERIFIER_MODEL,
            messages=[
                {"role": "system", "content": SUPPLEMENT_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=VERIFIER_SUPPLEMENT_MAX_TOKENS,
            timeout=VERIFIER_TIMEOUT,
        )
        text = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        logger.warning("[审查] 补充说明生成失败: %s: %s", type(exc).__name__, exc)
        return None
    return re.sub(r"^```.*?\n|```$", "", text, flags=re.S).strip() or None
