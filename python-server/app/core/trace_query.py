"""Trace 查询：把 `trace_span` 行还原成一次请求的调用链。

只做读，写入在 `tracer.py`。两个使用方：

- `GET /api/traces/{trace_id}`（默认关闭）；
- 排障页 `#/debug/trace`。

**脱敏是硬要求**：attrs 里可能出现会话 id、文件 id、用户问题片段。
接口默认关闭之外，返回前还要丢掉身份字段、截断长文本。
"""
import json
from datetime import datetime
from typing import Any, Optional

from app.core.tracer import connect

# 和排障无关，只会泄露身份/会话关系
_DROP_KEYS = {
    "user_id",
    "visitor_id",
    "session_id",
    "conversation_id",
    "cid",
    "file_id",
}
_MAX_TEXT = 50
_MAX_LIST = 10

# 总耗时到这条线算「慢请求」（和 ecom 的排障页口径一致）
SLOW_MS = 3000


def _parse_time(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _duration_ms(start_at: str, end_at: Optional[str]) -> Optional[int]:
    start = _parse_time(start_at)
    end = _parse_time(end_at) if end_at else None
    if start is None or end is None:
        return None
    return max(0, round((end - start).total_seconds() * 1000))


def _scrub(key: str, value: Any) -> Any:
    """按字段名丢弃/截断；递归处理嵌套 dict 与 list。"""
    if isinstance(value, dict):
        return {
            child_key: _scrub(child_key, child_value)
            for child_key, child_value in value.items()
            if child_key not in _DROP_KEYS
        }
    if isinstance(value, list):
        return [_scrub(key, item) for item in value[:_MAX_LIST]]
    if isinstance(value, str) and len(value) > _MAX_TEXT:
        return value[:_MAX_TEXT] + "…"
    return value


def _parse_attrs(raw: Optional[str]) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {"raw": raw[:_MAX_TEXT]}
    if not isinstance(data, dict):
        return {"value": data}
    return {
        key: _scrub(key, value) for key, value in data.items() if key not in _DROP_KEYS
    }


def _status(spans: list[dict[str, Any]], duration_ms: Optional[int]) -> str:
    """error 优先于 slow：失败请求再慢也只是失败。"""
    for span in spans:
        if span["end_at"] is None or span["attrs"].get("ok") is False:
            return "error"
    if duration_ms is not None and duration_ms >= SLOW_MS:
        return "slow"
    return "ok"


def get_trace(trace_id: str) -> Optional[dict[str, Any]]:
    """一次请求的完整调用链；查不到返回 None。

    span 按 `start_at, id` 排序 —— 同一毫秒内的父子节点用写入顺序兜底。
    """
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT span_id, parent_span_id, name, start_at, end_at, attrs
            FROM trace_span
            WHERE trace_id = ?
            ORDER BY start_at, id
            """,
            (trace_id,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return None

    spans = [
        {
            "span_id": row["span_id"],
            "parent_span_id": row["parent_span_id"],
            "name": row["name"],
            "start_at": row["start_at"],
            "end_at": row["end_at"],
            "duration_ms": _duration_ms(row["start_at"], row["end_at"]),
            "attrs": _parse_attrs(row["attrs"]),
        }
        for row in rows
    ]

    starts = [span["start_at"] for span in spans]
    ends = [span["end_at"] or span["start_at"] for span in spans]
    started_at = min(starts)
    duration_ms = _duration_ms(started_at, max(ends))
    return {
        "trace_id": trace_id,
        "started_at": started_at,
        "duration_ms": duration_ms,
        "status": _status(spans, duration_ms),
        "spans": spans,
    }


def tool_calls_for(trace_id: str) -> list[dict[str, Any]]:
    """从一轮 trace 里提取实际执行的 MCP 工具（评测用）。

    只认 `tool:mcp:<name>`：`tool:gate` 是决策、`tool:plan` 是计划，
    都没有真正执行；把计划当调用会系统性高估工具使用。
    """
    trace = get_trace(trace_id)
    if not trace:
        return []
    calls: list[dict[str, Any]] = []
    for span in trace["spans"]:
        name = span["name"]
        if not name.startswith("tool:mcp:"):
            continue
        attrs = span["attrs"]
        calls.append({
            "name": name[len("tool:mcp:"):],
            "code": attrs.get("code") or ("ok" if attrs.get("tool_ok") else "error"),
        })
    return calls
