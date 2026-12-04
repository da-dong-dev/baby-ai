# Plan：模型自主选择 MCP 工具（A 方案）

> 对应 spec：`docs/specs/2026-12-03-mcp-main-chat.md`
> 原则：工具是增强项；gate/planner/executor 任一失败都退回原 RAG，不阻断回答。

---

## Task 1：MCP server 增加成长快照工具

**文件**

- `mcp-server/weather_server.py`（暂不重命名，避免动现有 `/api/agent/mcp`）
- 新工具 `get_growth_snapshot`

**实现**

- `GROWTH_DB_PATH` 从环境变量读取；client 启动子进程时传绝对路径；
- 只读 `children` / `records`，取每个宝宝最新一条；
- 计算记录时的 `age_months` / `age_days`；
- 无档案返回 `{"children": []}`；
- 工具 schema **不包含 `user_id`**（执行器注入）。

**测试**

- 有档案 / 无档案 / 多宝宝 / 无记录；
- 用户隔离：A 的 user_id 拿不到 B 的宝宝。

---

## Task 2：MCP client 支持 env 与单例

**文件**

- `app/services/agent/mcp_client.py`
- 新增 `app/services/agent/mcp_runtime.py`

**实现**

- `connect_sync(script, env=None)`；
- 注入 `GROWTH_DB_PATH` 绝对路径；
- 惰性单例 + 锁；主聊天和 `/api/agent/*` 共用；
- `main.py` 去掉全局 `mcp_client`，改用 `get_mcp_client()`。

**测试**

- 单例只创建一次；
- 连接失败返回 None/可捕获异常；
- 现有 `/api/agent/mcp` 不回归。

---

## Task 3：gate（粗筛）

**文件**

- 新增 `app/services/mcp_planner/tool_gate.py`

**接口**

```python
def should_plan_tools(question: str, intent: str) -> tuple[bool, str]
```

**规则（宽信号，宁多勿漏）**

- 成长/数据词命中 → true；
- 宝宝指代（宝宝/孩子/娃/儿子/女儿/我家）+ 数据问法（多少/多高/多重/怎么样/正常吗/达标吗/查一下/看一下/有记录吗）→ true；
- 天气词 + 可提取城市 → true；
- 意图为 `daily_care` / `general` 且含宝宝指代 → true（兜底）；
- `off_topic` / `emergency` → false；
- 其余 → false。

**接口补充**

```python
def should_plan_tools(question: str, intent: str, has_children: bool) -> tuple[bool, str]
```

`has_children` 由路由层查 `growth_store.list_children(user_id)` 得到：
没有宝宝档案时，成长类问题不进 planner（问了也查不到，避免浪费调用）。

**测试**

- “我家宝宝最近身高体重怎么样” → true；
- “我娃多高了” → true（宽词表覆盖变体）；
- “宝宝发育正常吗” → true；
- “明天北京天气怎么样” → true；
- “宝宝发烧怎么办” → false（没有数据问法）；
- “今天心情不好” → false；
- “宝宝身高标准是多少” 且有档案 → true；无档案 → false；
- `emergency` / `off_topic` → false；
- 返回原因字符串，供 trace 使用。

---

## Task 4：tool_planner（模型选工具）

**文件**

- 新增 `app/services/mcp_planner/tool_planner.py`

**接口**

```python
@dataclass(frozen=True)
class ToolPlan:
    name: str
    args: dict
    raw: str = ""

def plan_tools(question: str, history: list, *, timeout: float = 8) -> ToolPlan | None
```

**实现**

- 用 `create_completion(..., tools=[...], temperature=0, max_tokens=...)`；
- 只暴露 `get_growth_snapshot` / `get_weather` 两个 schema；
- 模型返回 tool_call → 解析 JSON；无 tool_call → None；
- 解析失败/超时 → None；
- 模型只能给业务参数；出现 `user_id` 等字段在 executor 丢弃；
- 建议用 `deepseek-chat`，避免推理模型思维链吃预算/拖慢首字。

**测试**

- 模型选 growth → ToolPlan；
- 模型选 weather → ToolPlan；
- 模型不选 → None；
- 非法 JSON/超时 → None；
- 模型传 user_id → plan 里保留但 executor 必须丢弃（在 Task 5 验证）。

---

## Task 5：tool_executor（安全执行）

**文件**

- 新增 `app/services/mcp_planner/tool_executor.py`

**接口**

```python
def execute_tool(plan: ToolPlan, *, user_id: str) -> ToolResult
```

**检查顺序**

1. 工具白名单；
2. 丢弃 schema 外参数（含 `user_id`）；
3. `child_id` 归属校验（`growth_store.get_child(user_id, child_id)`）；
4. 参数类型/枚举校验；
5. MCP 调用，5s 超时；
6. 结果转文本（限长）。

**测试**

- 正常 growth / weather；
- 未知工具拒绝；
- 模型塞 `user_id` 被丢弃且使用服务端身份；
- 别人的 child_id 拒绝；
- 超时/异常返回失败结果，不抛；
- 参数类型错误拒绝。

---

## Task 6：接入主聊天

**文件**

- `app/services/chat_service.py`
- `app/services/prompt.py`（工具结果格式）

**流程**

- `get_rag_context` 在意图路由后：
  ```
  gate → planner → executor → tool_context
  ```
- `tool_context` 传给 `_build_messages`，放在系统提示、摘要之后；
- 不命中/失败时 `tool_context=""`，其余不变；
- trace：`tool:gate` / `tool:plan` / `tool:mcp:<name>`；
- 增加开关 `MCP_TOOL_PLANNER_ENABLED`（默认 `false`）；
- `/api/meta` 暴露 `mcp_tool_planner_enabled` / `tool_planner_model`，
  让 evalflow 的 run 快照能证明这次有没有开工具决策。

**测试**

- gate 命中 + planner 选 growth + executor 成功 → prompt 含【工具结果】；
- gate 未命中 → 不调用 planner；
- planner 超时 → 不注入，回答正常；
- executor 拒绝越权 → 不注入；
- 普通问题回归；
- trace span 断言。

**流式进度（2026-12-04 补）**

- [x] `_prepare_tool_context` 接收 `on_status`，执行前发「正在查询天气…」等；
- [x] `execute_rag_stream` 用 `asyncio.Queue` 把线程池状态转成 `event: status`；
- [x] 前端 `onStatus` 写入 `message.status`，`TypingIndicator` 显示阶段文案；
- [x] 空回答阶段只渲染一个 `TypingIndicator`，去掉重复头像和空气泡；
- [x] 测试：status 事件先于 references 到达；工具文案映射。

---

## Task 7：端到端与回归

**手工用例**

| 问题 | 预期 |
|---|---|
| 我家宝宝最近身高体重怎么样 | planner 选 growth，回答含库中最新数字 |
| 宝宝头围 44 正常吗 | planner 选 growth，带记录日期；不做百分位 |
| 明天北京天气适合带宝宝出门吗 | planner 选 weather |
| 宝宝发烧怎么办 | gate 不命中或 planner 不选工具，走 RAG |
| 用户 B 问“我家宝宝身高” | 不出现用户 A 的数据 |
| MCP server 停掉后问成长 | 回答正常降级，trace 有失败 span |

**回归/指标**

- 现有 pytest 全绿；
- 5 条普通育儿问题回答无明显变化；
- 工具类 TTFT 增加 ≤3s，非工具类不变；
- 10 条候选问题工具选择正确 ≥8 条。

---

## 工期

| Task | 工期 |
|---|---|
| 1 MCP 成长工具 | 0.25 天 |
| 2 client env + 单例 | 0.25 天 |
| 3 gate | 0.25 天 |
| 4 planner | 0.5 天 |
| 5 executor + 安全 | 0.5 天 |
| 6 接入 + trace | 0.5 天 |
| 7 手工/回归 | 0.5 天 |
| **合计** | **约 2.5 天** |

## 回滚

- `MCP_TOOL_PLANNER_ENABLED=false` 即完全退回原 RAG；
- gate 未命中时无额外调用；
- 不改数据库、不改现有 API 契约。

## 待确认

1. gate 范围是否接受？
2. planner 用 `deepseek-chat` 是否接受？
3. 默认开关：`false`（推荐，评测/演示实例再开）还是 `true`？
4. v1 最多 1 个 tool_call，是否接受？
