"""生成前语义证据闸（参考 MewHelp 的 selfcheck）。

和 `citation.py` 的区别：
- `citation.py` 只看「有没有引用、编号是否合法」；
- 这里看「资料是否覆盖了回答问题所需的关键事实」。

为什么放在生成前：生成后才发现资料不覆盖，只能删掉正确答案或整段拒答；
生成前判断不覆盖，就可以走「不用引用、按通用知识回答」，不伤害 correctness。

失败按「未覆盖」处理（fail-open）：
闸挂了就不再强制引用，避免把正常回答删窄。
"""
import json
from dataclasses import dataclass, field

from app.core.config import EVIDENCE_GATE_MODEL, EVIDENCE_GATE_TIMEOUT

MAX_EVIDENCE_ITEMS = 5
MAX_EVIDENCE_CHARS = 600

SYSTEM = """你判断「资料」是否足以回答「问题」。

只判断覆盖，不判断医学对错、不回答问题。
覆盖 = 资料足以回答问题的**核心**（主要结论、主阈值、主要处理方向）。
不要求覆盖所有细节或所有剂量；只有连核心结论都撑不住、或回答必须依赖资料里完全没有的数字时，
才判 covered=false。

只输出 JSON：
{"covered": true|false, "missing": ["缺少的关键事实"], "reason": "一句话"}"""


def _extract_json(raw: str):
    """从模型输出里抠出 JSON 对象。

    模型偶尔会裹一层 ```json 或前后加解释文字（和 `upload_classify` 同样的处理）：
    找第一个 `{` 到最后一个 `}` 再解析。失败返回 None，由调用方 fail-open。
    """
    if not raw:
        return None
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(raw[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


@dataclass(frozen=True)
class CoverageResult:
    ok: bool
    covered: bool = False
    missing: list[str] = field(default_factory=list)
    reason: str = ""
    # 闸自身失败（超时/JSON 解析/网络）的异常类型。fail-open 之后
    # covered 也是 False，和「真的不覆盖」混在一起；A/B 时必须能区分，
    # 否则会把「闸没跑起来」误读成「资料不覆盖」。
    error: str = ""


def _evidence(references: list) -> str:
    lines = []
    for i, ref in enumerate(references[:MAX_EVIDENCE_ITEMS], start=1):
        text = ref.get("text") if isinstance(ref, dict) else getattr(ref, "text", "")
        lines.append(f"【资料 {i}】{(text or '')[:MAX_EVIDENCE_CHARS]}")
    return "\n\n".join(lines)


def check_coverage(question: str, references: list) -> CoverageResult:
    if not references:
        return CoverageResult(ok=False, covered=False, reason="无参考资料")

    prompt = f"## 问题\n{question}\n\n## 资料\n{_evidence(references)}"
    try:
        from app.services.llm import create_completion

        response = create_completion(
            model=EVIDENCE_GATE_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=512,
            timeout=EVIDENCE_GATE_TIMEOUT,
        )
        raw = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        # 闸失败 → 不强制引用（fail-open），保留正常回答。
        # 异常类型要带出去：A/B 时「超时」和「解析失败」的处理方式不同
        # （前者该调大 EVIDENCE_GATE_TIMEOUT，后者该改 prompt/输出格式）。
        return CoverageResult(ok=False, covered=False, error=type(exc).__name__)

    data = _extract_json(raw)
    if data is None:
        return CoverageResult(ok=False, covered=False, error="NoJSON")

    missing = data.get("missing")
    return CoverageResult(
        ok=True,
        covered=data.get("covered") is True,
        missing=[str(item)[:100] for item in missing[:5]] if isinstance(missing, list) else [],
        reason=str(data.get("reason") or "")[:200],
    )
