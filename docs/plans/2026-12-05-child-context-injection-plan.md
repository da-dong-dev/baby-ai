# Plan：宝宝档案注入主聊天（B2）

> 对应 spec：`docs/specs/2026-12-05-child-context-injection.md`

## Task 1：配置与 meta

**文件**：`python-server/app/core/config.py`、`python-server/app/main.py`、`.env.example`

- [x] `CHILD_CONTEXT_ENABLED`（默认 true）；
- [x] `CHILD_CONTEXT_MAX_CHILDREN`（默认 3）；
- [x] `/api/meta` 暴露 `child_context_enabled` / `child_context_max_children`；
- [x] meta 测试断言两个字段。

## Task 2：取最近一条记录

**文件**：`python-server/app/services/growth_store.py`

- [x] `get_latest_record(user_id, child_id)`：join `children` 校验归属，
      按 `date DESC, created_at DESC` 取一条；
- [x] 不存在的宝宝 / 不属于该用户 → None；
- [x] 测试：有记录、无记录、跨用户拿不到。

## Task 3：格式化（纯函数）

**文件**：新增 `python-server/app/services/child_context.py`

- [x] `format_child_context(children, today=None) -> str`：
  - 宝宝姓名、性别、出生日期、实时月龄；
  - 最近记录日期 + 「N 天前」+ 身高/体重/头围/睡眠/尿布（只列有值字段）；
  - 无记录时写「暂无」；
  - 超过上限时提示「另有 N 个宝宝未列出」；
  - 固定提示：数据非指令、多宝宝先确认、月龄可直接用（不要反问）、
    只有记录值可能过期、不做百分位/诊断。
- [x] `build_child_context(user_id)`：`list_children` + `get_latest_record`，
      异常返回空串并 warning；
- [x] 不注入 notes / feeding / 分析结果。

**测试**：`python-server/tests/test_child_context.py`

- 空列表 → 空串；
- 单宝宝无记录；
- 单宝宝有记录（字段/日期/天数）；
- 记录很旧；
- 多宝宝 + 超上限提示；
- 出生日期/记录日期非法时不崩；
- 月龄边界（今天生日、月末出生）。

## Task 4：接入主聊天

**文件**：`python-server/app/services/chat_service.py`

- [x] `_build_messages(..., child_context="")`，放在意图 prompt 之后、摘要之前；
- [x] `get_rag_context` 在工具阶段后构建（受开关控制），trace `child:context`；
- [x] `can_cache_answer = not history and not file_id and not child_context`；
- [x] 无宝宝 → 空串，行为与旧版一致；
- [x] 测试：注入成功、无宝宝不注入、有上下文时答案缓存关闭、多租户隔离。

## Task 5：测试隔离

**文件**：`python-server/tests/conftest.py`

- [x] autouse fixture 把 `chat_service.build_child_context` 默认 patch 成空串，
      避免现有测试受真实 `data/growth.db` 影响；
- [x] B2 测试按需覆盖成真实/假数据。

## Task 6：文档与手工验收

- [x] README 功能列表补「宝宝档案注入」；
- [x] `docs/todo.md` 第 1 条状态改为已完成，记录决策与结果；
- [ ] 手工验收（部署后做）：
  1. 有档案账号问「宝宝最近不爱吃奶」→ 回答出现月龄，建议匹配；
  2. 旧记录（3 个月前）→ 模型先确认最新情况；
  3. 无档案账号 → 回答与旧版一致；
  4. Bob 问同样问题 → 不出现 Alice 的宝宝。

## 工期

| Task | 工期 |
|---|---|
| 1 配置/meta | 0.1 天 |
| 2 store | 0.1 天 |
| 3 格式化 + 测试 | 0.4 天 |
| 4 接入 + 测试 | 0.5 天 |
| 5 测试隔离 | 0.1 天 |
| 6 文档/手工 | 0.2 天 |
| **合计** | **约 1.4 天** |
