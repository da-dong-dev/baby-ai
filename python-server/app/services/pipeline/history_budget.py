"""对话历史的 token 预算与摘要。

## 为什么需要

原实现固定取最近 16 条历史（`MAX_CONTEXT_MESSAGES`）。两个问题：

1. 16 条中文长回答可能超过上下文，挤掉检索证据；
2. 超过 16 条的早期事实直接丢失，用户问「前面说的那个牌子」时接不上。

## 做法

- 按 **token 预算**而不是条数挑选：从最新往回装，装不下就停；
- 装不下的旧消息，攒够一批后压成一段事实摘要（调一次 LLM，temperature=0）；
- 摘要边界用 `messages.id` 锚定，不用「第几条」——存储层裁剪会让序号漂移；
- 摘要失败/超时（3s）保留旧摘要，本轮照常回答。

**token 是估算不是分词**：中文按 1 字 1 token，英文按 4 字符 1 token。
对 DeepSeek 的中文大致成立，用来做预算足够，不值得为此引入 tiktoken。

## 预算怎么分

| 项 | token |
|---|---|
| 总预算 | 8000 |
| 系统提示 + 安全规则 | 1200 |
| 检索证据 | 2000 |
| 输出预留 | 800 |
| 摘要段 | 600 |
| **历史可用** | **3400** |
"""
import time
from dataclasses import dataclass
from typing import Optional

from app.core.config import DEEPSEEK_MODEL
from app.utils.logger import logger

TOTAL_BUDGET = 8000
SYSTEM_RESERVE = 1200
EVIDENCE_RESERVE = 2000
OUTPUT_RESERVE = 800
SUMMARY_RESERVE = 600
HISTORY_BUDGET = (
    TOTAL_BUDGET - SYSTEM_RESERVE - EVIDENCE_RESERVE - OUTPUT_RESERVE - SUMMARY_RESERVE
)

# 每条消息除正文外还有 role/结构开销
_MESSAGE_OVERHEAD = 4
# 攒够这么多条（或这么多 token）才值得调一次摘要模型，否则只是丢弃最老的
SUMMARY_MIN_MESSAGES = 4
SUMMARY_MIN_TOKENS = 200
# 单次摘要最多吃多少条：积压 80 条时一次发 2.4 万字符，3s 超时几乎不可能成功。
# 分批摘，`cover_id` 只推进到这一批的最大 id，剩下的下一轮继续。
SUMMARY_MAX_MESSAGES = 12
SUMMARY_MAX_TOKENS = 300
SUMMARY_TIMEOUT = 3.0
# 摘要输入单条截断：摘要要的是事实，不是原文
SUMMARIZE_MSG_CHARS = 300

# 摘要失败后冷却 60 秒：持续故障时不要每轮都等满 3s 超时。
# 全局而不是按会话：失败通常是上游不可用，不是某个会话的特例。
_SUMMARY_COOLDOWN_SECONDS = 60
_summary_blocked_until = 0.0


def _summary_allowed() -> bool:
    return time.monotonic() >= _summary_blocked_until


def _block_summary() -> None:
    global _summary_blocked_until
    _summary_blocked_until = time.monotonic() + _SUMMARY_COOLDOWN_SECONDS


SUMMARIZE_SYSTEM = """你把一段育儿对话压缩成事实摘要，供后续轮次继续对话。

要求：
1. 只保留事实：孩子的月龄/症状/已采取的措施、用户提到的偏好、此前给出的结论；
2. 不写对话过程、不写寒暄、不做评价；
3. 200 字以内，用中文分条列出；
4. 如果给了「已有摘要」，把它和新对话合并成一份，不要重复。"""


def estimate_tokens(text: str) -> int:
    """粗估 token：中文 1 字 ≈ 1 token，其余 4 字符 ≈ 1 token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "一" <= ch <= "鿿")
    other = len(text) - cjk
    return cjk + (other + 3) // 4 + 1


def estimate_message_tokens(message: dict) -> int:
    return estimate_tokens(message.get("content") or "") + _MESSAGE_OVERHEAD


@dataclass(frozen=True)
class HistoryPlan:
    """一次预算规划的结果。"""

    messages: list[dict]        # 装进上下文的历史（时间正序）
    dropped: list[dict]         # 装不下的旧消息（全部）
    summary_batch: list[dict]   # 本轮实际送去摘要的最老一批（受上限约束）
    summary: str                # 已有摘要（本轮先用它）
    should_summarize: bool
    cover_id: int               # 摘要若成功，覆盖到这批消息的最大 id

    @property
    def used_tokens(self) -> int:
        return sum(estimate_message_tokens(m) for m in self.messages)


def plan_history(
    messages: list[dict],
    *,
    summary: str = "",
    up_to_id: int = 0,
    budget: int = HISTORY_BUDGET,
) -> HistoryPlan:
    """按预算挑历史，并判断是否需要生成新摘要。

    `messages` 需要带 `id`（服务端存储的原始行）。`id <= up_to_id` 的消息
    已被摘要覆盖，不再重复进上下文。
    """
    candidates = [
        m
        for m in messages
        if m.get("id", 0) > up_to_id
        and m.get("role") in ("user", "assistant")
        and (m.get("content") or "").strip()
    ]

    selected_rev: list[dict] = []
    used = 0
    for message in reversed(candidates):
        cost = estimate_message_tokens(message)
        # 至少保留最近一条：否则预算被证据吃满时，模型连上一句都看不到
        if selected_rev and used + cost > budget:
            break
        selected_rev.append(message)
        used += cost

    selected = list(reversed(selected_rev))
    selected_ids = {m["id"] for m in selected}
    dropped = [m for m in candidates if m["id"] not in selected_ids]

    # 只摘最老的一批：积压再多也不给摘要模型塞无限长的 prompt
    batch = dropped[:SUMMARY_MAX_MESSAGES]
    batch_tokens = sum(estimate_message_tokens(m) for m in batch)
    should = bool(batch) and (
        len(batch) >= SUMMARY_MIN_MESSAGES or batch_tokens >= SUMMARY_MIN_TOKENS
    )
    cover_id = max((m["id"] for m in batch), default=up_to_id)
    return HistoryPlan(
        messages=selected,
        dropped=dropped,
        summary_batch=batch,
        summary=summary,
        should_summarize=should,
        cover_id=cover_id,
    )


def fit_messages(messages: list, budget: int = HISTORY_BUDGET) -> list:
    """没有消息 id 时（客户端历史）只做预算截断，不生成摘要。

    从最新往回装，返回顺序与输入一致；类型保持不变（dict / ChatHistoryEntry）。
    """
    kept: list = []
    used = 0
    for message in reversed(messages):
        content = message["content"] if isinstance(message, dict) else message.content
        cost = estimate_tokens(content) + _MESSAGE_OVERHEAD
        if kept and used + cost > budget:
            break
        kept.append(message)
        used += cost
    return list(reversed(kept))


def summarize(existing: str, dropped: list[dict]) -> Optional[str]:
    """把旧消息压成事实摘要；失败返回 None（调用方保留旧摘要）。

    走 `create_completion` 而不是 `call_deepseek`：后者失败会返回兜底话术，
    这里需要区分「真的摘要」和「服务繁忙」，而且要用 3s 超时。
    """
    if not _summary_allowed():
        logger.info("[上下文] 摘要冷却中，本轮沿用旧摘要")
        return None

    transcript = "\n".join(
        f"{'用户' if m.get('role') == 'user' else '助手'}："
        f"{(m.get('content') or '')[:SUMMARIZE_MSG_CHARS]}"
        for m in dropped
    )
    prompt = transcript
    if existing:
        prompt = f"已有摘要：\n{existing}\n\n新增对话：\n{transcript}"
    try:
        from app.services.llm import create_completion

        response = create_completion(
            model=DEEPSEEK_MODEL,
            messages=[
                {"role": "system", "content": SUMMARIZE_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=SUMMARY_MAX_TOKENS,
            timeout=SUMMARY_TIMEOUT,
        )
        content = (response.choices[0].message.content or "").strip()
    except Exception as e:
        _block_summary()
        logger.warning("[上下文] 摘要生成失败，保留旧摘要: %s: %s", type(e).__name__, e)
        return None
    if not content:
        _block_summary()
        logger.warning("[上下文] 摘要为空，保留旧摘要")
        return None
    return content
