# MCP 工具真实命中验证

> 日期：2026-12-10
> 环境：`https://baby.da-dong.com`（main `ce9c5a4`）
> 结论：`get_growth_snapshot` 与 `get_weather` 均在公网真实命中（`code=ok`）；
> 删除宝宝档案后同一问题不再调用工具，说明 gate 与身份绑定生效。

---

## 1. 配置确认

`GET /api/meta`：

```json
{
  "mcp_tool_planner_enabled": true,
  "tool_planner_model": "deepseek-chat",
  "child_context_enabled": true,
  "collections": {
    "rag_samples": 15,
    "rag_medical": 77821
  }
}
```

服务器端 `MCP_TOOL_PLANNER_ENABLED=true`，MCP server 通过
`docker-compose.server.yml` 挂载到 `/app/mcp-server`。

---

## 2. 测试身份与数据

使用固定访客身份，避免污染真实用户：

```text
X-Visitor-Id: mcp-verify-20261210
child_id: c_51598014
name: MCP验证宝宝
birthDate: 2025-06-01
record: 2026-12-01, height=80.5, weight=10.6, headCircumference=46.2
```

创建接口：

```bash
curl -X POST https://baby.da-dong.com/api/growth/children \
  -H 'Content-Type: application/json' \
  -H 'X-Visitor-Id: mcp-verify-20261210' \
  -d '{"name":"MCP验证宝宝","birthDate":"2025-06-01","gender":"female"}'

curl -X POST https://baby.da-dong.com/api/growth/children/c_51598014/records \
  -H 'Content-Type: application/json' \
  -H 'X-Visitor-Id: mcp-verify-20261210' \
  -d '{"date":"2026-12-01","height":80.5,"weight":10.6,"headCircumference":46.2}'
```

---

## 3. 成长工具命中

请求：

```json
{
  "message": "我家宝宝最近身高体重怎么样？",
  "session_id": "mcp-verify-session-1",
  "history": []
}
```

响应关键字段：

```json
{
  "tool_calls": [
    { "name": "get_growth_snapshot", "code": "ok" }
  ],
  "usage": { "prompt_tokens": 4532, "completion_tokens": 1141 }
}
```

`X-Trace-Id: 6fc5f6bf0de644d5`

回答内容带出了测试档案的真实值：

> 宝宝最近一次记录是 **2026-12-01（18 个月）**：身高 80.5cm、体重 10.6kg、头围 46.2cm。

验证点：

- gate 命中 `growth`；
- planner 选择 `get_growth_snapshot`；
- executor 注入 `user_id`，MCP server 读到该用户的宝宝档案；
- 回答使用工具结果，而不是模型编造。

---

## 4. 天气工具命中

请求：

```json
{
  "message": "明天北京天气怎么样，适合带宝宝出门吗？",
  "session_id": "mcp-verify-session-2",
  "history": []
}
```

响应关键字段：

```json
{
  "tool_calls": [
    { "name": "get_weather", "code": "ok" }
  ],
  "usage": { "prompt_tokens": 2266, "completion_tokens": 1291 }
}
```

`X-Trace-Id: 692609a577cb4ffb`

回答使用实时天气：

> 明天北京晴天，最高 -2℃、最低 -8℃，可以出门但要短时、挑时段、裹严实。

验证点：

- 天气 gate 需要「天气词 + 城市」，本例同时满足；
- planner 填入 `city=北京`、`date=明天`；
- MCP server 调 `wttr.in` 成功，`code=ok`；
- 外部 API 失败时会降级为 `tool_unavailable`，不阻断回答。

---

## 5. 负向验证：无档案不调用工具

删除宝宝档案后，用同一访客身份再问同一个问题：

```bash
curl -X DELETE https://baby.da-dong.com/api/growth/children/c_51598014 \
  -H 'X-Visitor-Id: mcp-verify-20261210'
```

再用：

```json
{ "message": "我家宝宝最近身高体重怎么样？", "session_id": "mcp-verify-session-3" }
```

响应：

```json
{ "tool_calls": [] }
```

回答改为询问月龄、性别和具体数据，没有读取任何档案。

验证点：

- gate 的 `has_children` 检查生效；
- 没有档案时不会触发 `get_growth_snapshot`；
- 不会跨用户读取数据。

---

## 6. 清理

测试结束后已删除：

- 宝宝档案 `c_51598014`；
- 3 个测试会话 `mcp-verify-session-1/2/3`。

复查：

```json
GET /api/growth/children  → []
GET /api/sessions         → []
```

---

## 7. 边界与注意事项

- 这是**公网真实链路**验证，不是单元测试；planner 多一次 LLM 调用，天气工具依赖 `wttr.in`；
- gate 是粗筛：天气必须有城市、成长必须有宝宝档案，否则不进入 planner；
- 工具只读，白名单两个；模型传入的 `user_id` 会被 executor 丢弃并重新注入；
- `tool_calls` 只保留工具名和结果码，不保留参数值；
- 验证数据已清理，未改动真实用户数据。

---

## 8. 面试口径

> MCP 工具链在公网真实跑通过：给测试访客建宝宝档案和成长记录，问“最近身高体重”，
> 返回 `tool_calls: get_growth_snapshot / ok`，回答里带出 80.5cm、10.6kg、46.2cm；
> 问“明天北京天气”，返回 `get_weather / ok` 并给出实时温度。
> 删除档案后再问同一句，`tool_calls` 变成空数组，说明 gate 和身份绑定都生效。
> 工具只读、白名单两个，`user_id` 由服务端注入，模型伪造的参数会被丢掉。
