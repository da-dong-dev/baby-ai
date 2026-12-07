# 实施计划：评测字段（工具 + Token）

> 对应 spec：`docs/specs/2026-12-07-eval-tool-usage.md`。

1. `core/cost_tracker.py`：请求级 `ContextVar`，`record` 同时更新日账单与当前请求。
2. `models/chat.py`：`ChatResponse` 增加 `tool_calls`、`usage`。
3. `core/trace_query.py`：`tool_calls_for(trace_id)`，只认 `tool:mcp:<name>`。
4. `main.py` `/api/chat`：开始/结束请求级计量，返回两个新字段。
5. 测试：
   - `test_cost_tracker.py`：相邻请求不串用量；
   - `test_trace_query.py`：计划不算调用、只提取实际执行；
   - `test_api.py`：响应字段。
6. 验证：`uv run pytest -q`（目标 248 passed）。
