"""MCP 工具执行器：白名单、参数过滤、身份注入、归属校验、超时。

模型给的参数一律不可信：
- `user_id` 由登录态注入，模型传的同名字段直接丢弃；
- `child_id` 必须属于当前用户，否则按无数据处理（不泄露存在性）；
- 只允许两个只读工具，写工具不存在。
"""
import json
from dataclasses import dataclass
from typing import Optional

from app.core.config import MCP_TOOL_TIMEOUT
from app.services import growth_store
from app.services.mcp_planner.tool_planner import ToolPlan
from app.utils.logger import logger

ALLOWED_TOOLS = frozenset({"get_growth_snapshot", "get_weather"})
ALLOWED_ARGS = {
    "get_growth_snapshot": {"child_id"},
    "get_weather": {"city", "date"},
}
MAX_RESULT_CHARS = 4000


@dataclass(frozen=True)
class ToolExecution:
    ok: bool
    code: str = "ok"
    text: str = ""


def _fail(code: str) -> ToolExecution:
    return ToolExecution(ok=False, code=code)


def execute_tool(plan: ToolPlan, *, user_id: str) -> ToolExecution:
    """执行一个工具计划；never-raises，失败返回 code。"""
    if plan.name not in ALLOWED_TOOLS:
        return _fail("unknown_tool")

    # 只保留 schema 声明的参数；模型塞的 user_id 在这里被丢弃
    cleaned = {
        key: value
        for key, value in (plan.args or {}).items()
        if key in ALLOWED_ARGS[plan.name]
    }

    if plan.name == "get_growth_snapshot":
        child_id = cleaned.get("child_id")
        if child_id:
            if not isinstance(child_id, str):
                return _fail("invalid_arg")
            # 归属校验：不是当前用户的宝宝，按无数据处理
            if growth_store.get_child(user_id, child_id) is None:
                return _fail("not_found")
        args = {"user_id": user_id}
        if child_id:
            args["child_id"] = child_id
    else:  # get_weather
        city = cleaned.get("city")
        if not isinstance(city, str) or not city.strip():
            return _fail("invalid_arg")
        date = cleaned.get("date") or "今天"
        if date not in ("今天", "明天", "后天"):
            return _fail("invalid_arg")
        args = {"city": city.strip(), "date": date}

    try:
        # 延迟导入：mcp_client 顶层 import 了 chat_service，提前导入会形成环
        from app.services.agent.mcp_runtime import get_mcp_client

        client = get_mcp_client()
        text = client.call_tool(plan.name, args, timeout=MCP_TOOL_TIMEOUT)
    except Exception as exc:
        logger.warning("[工具执行] %s 失败: %s: %s", plan.name, type(exc).__name__, exc)
        return _fail("tool_unavailable")

    if not (text or "").strip():
        return _fail("empty_result")
    return ToolExecution(ok=True, code="ok", text=text[:MAX_RESULT_CHARS])
