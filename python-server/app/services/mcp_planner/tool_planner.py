"""让模型选择 MCP 工具（A 方案）。

模型只看到两个只读工具，**看不到 user_id**；身份由 executor 注入。
模型可以选一个工具，也可以不选；v1 最多执行一个 tool_call。
"""
import json
from dataclasses import dataclass
from typing import Any, Optional

from app.core.config import TOOL_PLANNER_MODEL, TOOL_PLANNER_TIMEOUT
from app.utils.logger import logger

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_growth_snapshot",
            "description": "查询当前用户宝宝档案和最近一次成长记录（身高/体重/头围/记录日期）",
            "parameters": {
                "type": "object",
                "properties": {
                    "child_id": {
                        "type": "string",
                        "description": "可选；不传则返回当前用户的全部宝宝",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "查询指定城市某一天的天气",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "城市名，如北京"},
                    "date": {
                        "type": "string",
                        "enum": ["今天", "明天", "后天"],
                        "description": "默认今天",
                    },
                },
                "required": ["city"],
            },
        },
    },
]

PLANNER_SYSTEM = """你可以调用只读工具来回答用户问题。

规则：
1. 只有确实需要真实数据时才调用工具；闲聊、通用育儿建议不要调用；
2. 最多调用一个工具；
3. 不要编造工具参数；不知道的城市/宝宝不要猜；
4. 工具结果由系统注入，你不需要在回答里复述 JSON。"""


@dataclass(frozen=True)
class ToolPlan:
    name: str
    args: dict
    raw: str = ""


def plan_tools(
    question: str,
    history: list | None = None,
    *,
    timeout: float = TOOL_PLANNER_TIMEOUT,
) -> Optional[ToolPlan]:
    """让模型决定是否调工具；失败/不调返回 None。"""
    messages: list[dict] = [{"role": "system", "content": PLANNER_SYSTEM}]
    for item in (history or [])[-4:]:
        role = item.get("role") if isinstance(item, dict) else getattr(item, "role", None)
        content = item.get("content") if isinstance(item, dict) else getattr(item, "content", None)
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question})

    try:
        from app.services.llm import create_completion

        response = create_completion(
            model=TOOL_PLANNER_MODEL,
            messages=messages,
            tools=TOOL_SCHEMAS,
            temperature=0,
            max_tokens=512,
            timeout=timeout,
        )
        message = response.choices[0].message
        calls = getattr(message, "tool_calls", None) or []
        if not calls:
            return None

        call = calls[0]
        raw_args = call.function.arguments or "{}"
        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        if not isinstance(args, dict):
            return None
        return ToolPlan(
            name=call.function.name,
            args=args,
            raw=raw_args if isinstance(raw_args, str) else json.dumps(raw_args),
        )
    except Exception as exc:
        logger.warning("[工具决策] 失败，按不调工具处理: %s: %s", type(exc).__name__, exc)
        return None
