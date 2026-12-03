# Harness 增强方案（分支 feat/harness-context-verifier）

> 2026-12-02。范围：上下文压缩、trace、审查 Agent、trace 查询页。
> 目标：每项都有「为什么做 / 怎么做 / 怎么验证」，不堆功能。

---

## 1. 上下文预算 + 摘要

### 现状

- 历史由 `pipeline/session.py` 存取，`chat_service` 取服务端历史或客户端历史；
- 只保留最近若干轮，没有 token 预算，也没有摘要；
- 长会话会超上下文，或者把早期关键信息挤掉。

### 方案

1. `services/pipeline/history_budget.py`
   - 总预算 8000 token，扣除系统提示、检索证据、输出预留、摘要段；
   - 字符估算：中文按 1 字 ≈ 1 token，英文按 4 字符 ≈ 1 token；
2. 超预算时，把最老一半消息压成事实摘要；
   - 摘要调用 DeepSeek，temperature=0，超时 3s；
   - 摘要失败/超时就保留旧摘要，本轮继续；
   - 摘要边界用消息 id 锚定，不用“第几条”；
3. `_build_messages` 使用「摘要 + 最近 K 轮 + 当前问题」。

### 验收

- 30 轮对话后仍能回答早期提到的事实；
- 摘要失败不影响回答；
- 单测覆盖：不超预算、超预算、摘要失败、边界回退。

---

## 2. trace_span 与阶段埋点

### 现状

- 只有日志，没有 trace 表；
- 排查「慢在检索、精排还是生成」只能靠猜。

### 方案

1. 新增 `trace_span` 表：`trace_id / span_id / parent_span_id / name / start_at / end_at / attrs`，`trace_id` 建索引；
2. 中间件生成或透传 `X-Trace-Id`，写入 ContextVar，响应头回写；
3. 埋点：
   - `intent:classify`
   - `retrieval:hybrid`
   - `rerank:bge`
   - `generate:llm`
   - `verify:grounding`（审查 Agent 上线后）
4. `record_span` 写失败只打日志，不影响主流程。

### 验收

- 任一请求能按 trace_id 还原阶段顺序和耗时；
- span 写入失败时接口仍正常。

---

## 3. 审查 Agent（生成 → 校验 → 重写/拒答）

### 现状

- 生成后直接返回，没有答案-证据一致性检查；
- v3 回归：correctness 0.983、faithfulness 0.244。

### 方案

1. `services/agents/verifier.py`
   - 输入：question、answer、references；
   - 输出 JSON：`supported / unsupported / verdict`；
   - temperature=0，超时 5s，失败按“通过”处理。
2. 触发条件（不是每轮都跑）：
   - 意图属于疾病/用药；或
   - 精排 top1 < 0.3；或
   - 答案长度 > 200 字。
3. 失败处理：
   - 少量 unsupported：严格 prompt 重写一次，追加 `event: correction`；
   - 大量 unsupported：追加拒答/就医提示，meta 标记 `ungrounded`；
   - 已流式输出的内容不撤回，前端把 correction 渲染成「补充说明」。
4. 评测：v3 改前/改后，faithfulness、correctness、拒答率、延迟。

### 验收

- faithfulness 上升；
- correctness 下降 ≤2pt；
- P50 延迟增加 ≤5s；
- 抽 5 条人工核对 verifier 没有明显误判。

---

## 4. trace 查询页（新增）

### 为什么 baby 也要有

- 移植 tracer 后，span 已落库，没有查看入口等于只做了一半；
- 面试讲「三个项目都有可观测性」时，baby 需要能现场演示；
- 排查「为什么这个回答慢/空」时，按 trace_id 看阶段耗时最直接。

### 和 ecom 的差异

| | ecom | baby |
|---|---|---|
| 用户 | 演示/内部 | C 端用户 |
| 入口 | 独立 `/traces` 页面 | 隐藏路由或仅开发模式 |
| 列表 | 最近失败/慢请求 | 只按 trace_id 查，不做列表 |
| 目的 | 排障 + 演示 | 排障 |

### 后端

```
GET /api/traces/{trace_id}
```

- 返回按 `start_at` 排序的 spans；
- `ENABLE_TRACE_API=false` 时返回 404，和 ecom 的 `/api/eval/*` 一致；
- attrs 脱敏：问题截断 50 字，去掉 user_id、file_id、会话 id。

### 前端

- 不做独立导航页，用隐藏路由：`/#/debug/trace?trace_id=xxx`；
- 只在 `import.meta.env.DEV` 或 `VITE_ENABLE_TRACE_VIEW=true` 时渲染入口；
- 内容：一个 Timeline，显示阶段名、耗时、状态，点开看 attrs。

### 验收

- 从响应头拿到 trace_id，页面能还原节点顺序和耗时；
- 生产构建默认不显示入口；
- 未开启接口时返回 404。

### 工期

0.5 天，放在 tracer 之后做，不单独占一天。

---

## 执行顺序

| 顺序 | 任务 | 工期 |
|---|---|---|
| 1 | 上下文预算 + 摘要 | 1 天 |
| 2 | trace_span + 埋点 | 1 天 |
| 3 | trace 查询接口 + 隐藏页 | 0.5 天 |
| 4 | 审查 Agent | 1.5 天 |

每天留 1 小时练项目讲法；分支验证通过后再合并 `main`。

---

## 实施记录（2026-12-02）

### 已完成：上下文预算 + 摘要

| 文件 | 变化 |
|---|---|
| `app/services/pipeline/history_budget.py` | 新增。token 估算、`plan_history()`、`fit_messages()`、`summarize()` |
| `app/services/pipeline/session.py` | 新增 `get_context_messages()`（带 id）、`get_summary()` / `save_summary()`、摘要表 |
| `app/services/chat_service.py` | `_prepare_context()` 接在取历史之后；`_build_messages()` 支持摘要段 |
| `tests/test_history_budget.py` | 10 条：估算、预算裁剪、摘要触发阈值、失败冷却 |
| `tests/test_context_budget_integration.py` | 5 条：摘要成功/失败、已有摘要复用、客户端历史回退 |

预算按方案里的 8000 总预算拆分（系统 1200 / 证据 2000 / 输出 800 / 摘要 600），
历史可用 3400。超出的旧消息攒够 4 条或 200 token 才调一次摘要，避免每轮都花钱。

**和方案的三处差异**：

1. **客户端历史没有消息 id**：服务端有历史时以服务端为准（它本来就存了同一批消息）；
   服务端为空时才回退客户端历史，并只做预算截断，不生成摘要 —— 没有 id 就没有稳定的摘要边界。
2. **摘要失败冷却 60 秒**：否则上游持续故障时，每一轮都会等满 3s 超时。
   冷却期内直接沿用旧摘要，不再发请求。
3. **单片摘要上限 12 条**：积压 80 条时一次发 2.4 万字符，3s 超时不可能成功。
   只摘最老一批，`cover_id` 推进到这一批的最大 id，剩下的下一轮继续。

**复审后补的失败路径**：

- `save_summary` 失败只降级成本轮内存摘要，不再让整轮请求 500；
- span 改用 `trace_span` 上下文管理器，阶段抛异常（含流式取消的 `GeneratorExit`）也落一条 `ok=false` + 异常类型；
- 补 `query:rewrite` 埋点，否则「慢在哪」缺了最容易慢的一环；
- `X-Trace-Id` 按 `^[A-Za-z0-9_-]{8,64}$` 校验，非法值换成服务端生成；
- `tests/conftest.py` 全局把会话库和 trace 库指到临时文件，接口测试不再写脏演示库。

### 已完成：trace_span 埋点

| 文件 | 变化 |
|---|---|
| `app/core/tracer.py` | 新增。`trace_span` 表、`record_span()`、`trace_span()` 上下文管理器 |
| `app/main.py` | 新增 trace 中间件：透传/生成 `X-Trace-Id`，响应头回写 |
| `app/services/chat_service.py` | 埋点：`intent:classify`、`retrieval:hybrid`、`rerank:bge`、`retrieval:file`、`generate:llm`、`context:budget`、`context:summarize` |
| `tests/test_tracer.py` | 5 条：落库、无 trace_id 跳过、上下文管理器、写失败不影响主流程 |
| `tests/test_api.py` | 1 条：`X-Trace-Id` 回写 |

span 写失败只记日志；attrs 只放阶段结果（意图、命中数、tier、token 数），
不放用户问题原文。

### 验证

- `163 passed`（原 116 条 + 新增 47 条）；
- 单条 span 写入是毫秒级 SQLite insert，检索仍在 threadpool 里跑；
- 线程池内 `trace_id_var` 可透传（有专门用例）；
- 测试跑完后真实 `data/sessions.db` 的 span 行数不变（= 0 新增）。

### 已完成：trace 查询接口 + 隐藏页

| 文件 | 变化 |
|---|---|
| `app/core/trace_query.py` | 新增。`get_trace()`：排序、耗时、状态（ok/slow/error）、attrs 脱敏 |
| `app/api/traces.py` | 新增。`GET /api/traces/{trace_id}`，`ENABLE_TRACE_API=false` 时 404 |
| `app/core/config.py` | 新增 `TRACE_API_ENABLED` |
| `client/src/services/trace-api.ts` | 新增。类型与后端一致；复用 `api.request` |
| `client/src/pages/TracePage.tsx` | 新增。输入 trace_id + Timeline |
| `client/src/main.tsx` | `#/debug/trace` 分流；仅 DEV 或 `VITE_ENABLE_TRACE_VIEW=true` |
| `.env.example` / `client/.env.example` | 补两个开关的说明 |
| `tests/test_trace_query.py` / `tests/test_traces_api.py` | 11 条：排序/耗时/状态/脱敏/缺失/开关 |

状态判定：任一 span `ok=false` 或未结束 → `error`；总耗时 ≥3s → `slow`；否则 `ok`。
脱敏：丢掉 `user_id` / `session_id` / `file_id` 等字段，字符串截断 50 字。

验证：`163 passed`；前端 `npm run build` 通过；TestClient 冒烟返回
`200 slow`（3.6s）、缺失 id `404`、开关关闭 `404`，span 顺序为
`intent:classify → retrieval:hybrid → generate:llm`。

**服务器排障步骤**：`.env` 加 `ENABLE_TRACE_API=true` 并重启后端（前端要看到页面，
还需 `client/.env` 加 `VITE_ENABLE_TRACE_VIEW=true` 后重新 build）。发一轮对话，
从响应头拿 `X-Trace-Id`，访问 `/#/debug/trace?trace_id=<id>`。排查完记得关掉。

### 已完成：审查 Agent（代码层）

| 文件 | 变化 |
|---|---|
| `app/services/agents/verifier.py` | 新增。`check()` JSON 归因校验、`revise()` 完整重写、`supplement()` 流式补充、`should_verify()` 触发策略 |
| `app/services/chat_service.py` | 非流式：校验后替换/拒答，被改过的答案不进缓存；流式：生成后追加 `event: correction`；`get_rag_context` 多返回 intent |
| `app/models/chat.py` | `ChatResponse.ungrounded` |
| `client/src/hooks/useSSE.ts` / `useChat.ts` | 处理 `correction` 事件 |
| `client/src/components/chat/MessageBubble.tsx` | 单独渲染「补充说明 / 安全提示」块 |
| `tests/test_verifier.py` / `tests/test_verifier_pipeline.py` | 30 条：解析、失败放行、触发矩阵、替换/拒答、流式顺序、缓存、span |

触发条件：开关打开 + 有 references +（高风险意图 / top1<0.3 / 回答>200 字）。
条数以 unsupported 列表为准：0 条 pass，1~2 条 revise，≥3 条 refuse。

**和原方案的一处差异**：流式场景的 correction 只生成「补充说明」而不是整段重写，
避免和已经发出的正文大面积重复；非流式仍是完整重写，保证评测的 faithfulness
看到的是修正后的答案。

验证：`193 passed`；前端 `npm run build` 通过。
`verify:grounding` span 记录 trigger/verdict/supported/unsupported/skipped。

### 待做

- **V7 评测**：服务器专用实例打开 `VERIFIER_ENABLED=true`，跑 evalflow `baby-blind-v3`，
  对比 faithfulness / correctness / 拒答率 / P50 延迟；
- 验收线：faithfulness 上升、correctness 下降 ≤2pt、P50 延迟增加 ≤5s、人工抽检 5 条。


---

## V7 复核（2026-12-03）：第一次结论作废

### 发生了什么

跑完基线 27 / 对照 26 后，diff 显示 25/25 条回答都变了，但查 `trace_span` 发现：

```json
{"trigger":"intent","verdict":"pass","verifier_ok":false,"supported":0,"unsupported":0}
```

**`verifier_ok=false` 表示每次 `check()` 都失败并 fail-open**——verifier 根本没有产出
verdict，更没有重写答案。25/25 的差异来自 baby 生成默认 `temperature=0.7` 的随机采样，
不是校验效果。

### 根因

baby 是推理模型（`deepseek-v4-flash`），思维链和正文共用 `max_tokens`。verifier 的
`check` 只给了 500、`revise` 给了 1200，思维链把预算吃光后 `content` 为空，
`_extract_json` 失败 → `ok=False` → 按通过处理。和
[`docs/pitfalls/reasoning-model-budget.md`](../pitfalls/reasoning-model-budget.md) 是同一个坑。

### 已修

| 项 | 改动 |
|---|---|
| token 预算 | `check/revise` 500/1200 → 4096；supplement 220 → 2048 |
| 失败可见 | 空内容/非法 JSON 打印 `finish_reason` 和 raw 前 200 字 |
| 校验模型 | 新增 `VERIFIER_MODEL`，可单独指定非推理模型（推荐 `deepseek-chat`） |
| 超时 | 默认 5s → 15s；用推理模型时建议 20s+ |
| 快照可审计 | `/api/meta` 暴露 `verifier_enabled` / `verifier_model` |
| 评测随机性 | 新增 `CHAT_TEMPERATURE`（默认 0.7）；评测实例设 0 |

### 重跑 V7 的前置条件

1. 评测实例 `.env`：
   ```
   VERIFIER_ENABLED=true
   VERIFIER_MODEL=deepseek-chat
   VERIFIER_TIMEOUT=15
   CHAT_TEMPERATURE=0
   ```
2. 重建 backend 后，先确认 `/api/meta` 里 `verifier_enabled=true`；
3. 建 run 后检查 `trace_span` 里 `verify:grounding` 的 `verifier_ok` 大部分为 `true`，
   再开始比分数；
4. 基线也要用同一份 `CHAT_TEMPERATURE=0` 重跑，否则两次仍是随机采样对比。

在满足这些条件之前，**不要用上一组「faithfulness −0.02」下结论**。


---

## V7 最终结果（2026-12-03）：两轮均未通过，停止迭代

### 第二轮（修复后，真正执行校验）

基线 run 28（`VERIFIER_ENABLED=false`、`CHAT_TEMPERATURE=0`）：

| 指标 | 基线 28 | 对照 | 变化 |
|---|---|---|---|
| faithfulness | 0.2567 | 0.2600 | +0.003 |
| answer_correctness | 0.9875 | 0.8500 | **−0.1375** |
| answer_relevance | 0.9625 | 0.8400 | **−0.1225** |
| rejection | 1.0 | 1.0 | 0 |

校验执行情况：25 条 span，`verifier_ok=15`；其中 `pass 7`、`revise 5`、`refuse 3`、
`no_references 10`。**只改了 8 条，correctness 就掉 13.75pt。**

### 结论

- 不是“拒答太多”：verdict 已按条数决定，refuse 从 5 降到 3；
- 是“只要重写就伤正确性”：5 条 revise 也贡献了明显跌幅；
- faithfulness 基本不动（+0.003），收益不足以抵消损失；
- **停止迭代，`VERIFIER_ENABLED` 默认关闭。**

### 保留价值

这是一个完整的负结果实验，面试可讲：

> 设计了生成-校验闭环，用同一评测集做两轮 A/B：第一轮发现推理模型预算导致校验静默失效；
> 修复后第二轮显示整段重写会把 correctness 拉低 13pt、faithfulness 不动，所以默认关闭。
> 结论是当前证据质量和流式约束下，后置校验不划算。

### 多 Agent 叙事转去哪里

不在 baby 主链路硬加 Supervisor/校验 Agent；改到 EvalFlow 的失败归因
（Planner → Investigator → Writer，只读、可演示、不影响线上回答）。
