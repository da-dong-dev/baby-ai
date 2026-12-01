"""Trace 查询 API（内部排障）。

默认关闭：`ENABLE_TRACE_API=false` 时 404，和公网聊天的隔离一致。
打开后也只有只读查询，attrs 返回前已脱敏（见 `core/trace_query.py`）。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/traces/{trace_id}` | 一次请求的全部 span，按开始时间排序 |
"""
from fastapi import APIRouter, Depends, HTTPException, Path

from app.core.config import TRACE_API_ENABLED
from app.core.trace_query import get_trace

router = APIRouter()


def _require_enabled() -> None:
    if not TRACE_API_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")


@router.get(
    "/api/traces/{trace_id}",
    dependencies=[Depends(_require_enabled)],
)
async def trace_detail(trace_id: str = Path(..., max_length=64)) -> dict:
    trace = get_trace(trace_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="Not Found")
    return trace
