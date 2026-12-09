# 评测字段：工具调用 + 请求级 Token

> 2026-12-07。配合 EvalFlow `2026-12-07-tool-token-eval-design.md`。

## 目标

`POST /api/chat` 给评测方返回本轮实际执行的 MCP 工具和本轮 LLM token 用量，
让 EvalFlow 能计算「工具选择正确率」并展示被测系统自己的成本。

## 契约

```json
{
  "answer": "...",
  "references": [],
  "tool_calls": [{"name": "get_weather", "code": "ok"}],
  "usage": {"prompt_tokens": 123, "completion_tokens": 45}
}
```

- `tool_calls`：只取 `tool:mcp:<name>` span；`tool:gate` / `tool:plan` 是决策与计划，不算执行；
- `usage`：请求级累计，不能读全局日账单；
- 未调用工具返回 `[]`；缓存命中时 usage 可能为 0。

## 实现要点

- `CostTracker` 增加 `ContextVar` 请求级收集器；
- `/api/chat` 前后 `begin_request` / `end_request`；
- `trace_query.tool_calls_for(trace_id)` 从本轮 span 提取实际工具；
- `ChatResponse` 增加可选字段，老客户端不受影响。

## 兼容性

- 不改流式接口；
- 不改 trace 表结构；
- 评测字段只在响应里追加，不改变现有语义。
