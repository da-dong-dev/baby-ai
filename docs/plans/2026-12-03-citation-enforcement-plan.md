# Plan：引用强制与无引用拒答（B3）

> 对应 spec：`docs/specs/2026-12-03-citation-enforcement.md`

## Task 1：引用工具（纯函数）

**文件**：新增 `app/services/pipeline/citation.py`

- [ ] `extract_citations(answer) -> set[int]`
- [ ] `has_valid_citation(answer, n_refs) -> bool`
- [ ] `is_refusal(answer) -> bool`：包含“资料不足/无法回答/建议就医/暂时没有查到”
- [ ] `should_enforce(references) -> bool`：
  - references 非空；
  - 有分数引用 max(score) >= `RAG_MIN_TOP_SCORE`。
- [ ] `citation_instruction(n_refs) -> str`：prompt 片段。

**测试**：`tests/test_citation.py`

- `[1]`、`[1][2]`、无引用、非法 `[99]`；
- 拒答文案豁免；
- 文件引用（score=None）不触发；
- 弱证据（max score < 0.1）不触发。

## Task 1.1：生成前语义证据闸

**文件**：`app/services/pipeline/evidence_gate.py`

- [x] `check_coverage(question, references)`：LLM 判断资料是否覆盖问题核心；
- [x] 覆盖 → 强制引用；不覆盖 → 按通用知识回答；
- [x] 超时/解析失败 fail-open（不强制引用）；
- [x] 配置 `EVIDENCE_GATE_MODEL=deepseek-chat`、`EVIDENCE_GATE_TIMEOUT=3`；
- [x] trace `citation:gate`：gate_ok / covered / missing / gate_error；
- [x] `GET /api/meta` 暴露 `citation_enforcement_enabled / evidence_gate_model /
      evidence_gate_timeout`，供 evalflow 快照记录。

**测试**：`tests/test_evidence_gate.py`

- 覆盖/不覆盖/超时 fail-open/无资料；
- 非 JSON → `error=NoJSON`；```json 包裹或前后夹解释仍能解析；
- 超时 → `error=TimeoutError`（用于区分「闸没跑起来」和「资料不覆盖」）。

## Task 2：Prompt 支持编号证据

**文件**：`app/services/prompt.py`、`app/services/chat_service.py`

- [ ] `buildPromptTest(user_message, context_docs, require_citations=False)`：
  - `True` 时证据编号为 `【资料 1】...`；
  - 追加引用规则。
- [ ] `get_rag_context` 调 `should_enforce(references)`，把结果传给 `_build_messages` / `buildPromptTest`。
- [ ] 不改现有默认行为（`require_citations=False`）。

**测试**

- 旧 prompt 断言不回归；
- require_citations=True 时包含 `【资料 1】` 和 `[1]` 规则。

## Task 3：非流式后置检查

**文件**：`app/services/chat_service.py`

- [ ] `call_deepseek` 后：
  - 若 `should_enforce` 且回答非拒答且无有效引用 → 用严格 prompt 重生成一次；
  - 仍无有效引用 → 替换为 `REFUSAL_TEXT`，返回 `ungrounded=True`；
- [ ] 重生成失败/空 → 保留原回答，不阻断。
- [ ] 被替换/重生成的答案不进缓存。
- [ ] trace `citation:check`：`valid/missing/regenerated/refused/skipped`。

**测试**

- 有引用 → 原回答；
- 无引用 → 重生成；
- 重生成仍无 → 拒答 + ungrounded；
- 拒答文案 → 豁免；
- 弱证据/无证据 → 跳过；
- 缓存不污染。

## Task 4：流式（v1 只改 prompt）

- [x] `get_rag_context` 对强证据传 `require_citations=True`；
- [x] 流式不做后置重生成/拒答；
- [ ] trace `citation:check skipped:stream`（可选，未做）。

## Task 5：v3 A/B（2026-12-04 完成，通过）

- [x] 基线：`CITATION_ENFORCEMENT_ENABLED=false`，run 33 / 35；
- [x] 对照：`CITATION_ENFORCEMENT_ENABLED=true`，run 34 / 36；
- [x] 对比两轮均值：correctness 0.9900 → 0.9825（−0.0075，门槛 −0.01）；
      faithfulness 0.2650 → 0.4067（+0.1417）；P50 29.4s → 30.5s（+1.1s）；
- [x] 达标 → 保留并默认开启；详见 spec §10。

## Task 6：文档

- [x] README 功能说明（引用强制，默认开启，附 A/B 结果）；
- [x] `.env.example` 与 config 默认值改为 true；
- [x] spec §10 记录两轮 A/B 结果、逐题归因与已知边界。

## 工期

| Task | 工期 |
|---|---|
| 1 工具 | 0.25 天 |
| 2 prompt | 0.25 天 |
| 3 非流式 | 0.5 天 |
| 4 流式 | 0.1 天 |
| 5 A/B | 0.5 天 |
| 6 文档 | 0.1 天 |
| **合计** | **约 1.5 天** |

## 已确认

1. 重生成后仍无引用：**拒答替换**（`ungrounded=true`）；
2. 流式只改 prompt、不做后置检查；
3. 阈值沿用 `RAG_MIN_TOP_SCORE=0.1`。

## Task 7：前端可交互引用（2026-12-04）

- [x] `client/src/utils/remarkCitations.ts`：文本节点里的 `[n]` → `#ref-n`，跳过代码块；
- [x] `MessageBubble` 引用胶囊 + Popover（标题 / 摘要 / 查看全部来源）；
- [x] 消息下方提示「[1] 是来源编号」；
- [x] 「引用 N 条」支持再点取消，面板回到最新一轮；
- [x] `npm run build` 通过（前端无单测）。
