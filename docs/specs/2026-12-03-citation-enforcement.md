# Spec：引用强制与无引用拒答（B3）

> 2026-12-03。状态：待确认。
> 目标：用确定性规则要求回答引用检索证据；不引入第二个 LLM 判官。
> 背景：V7 证明“生成后 LLM 校验”负收益；faithfulness 低的问题仍在，但解决方式改成
> 「prompt 要求引用 + 代码检查引用」。

---

## 1. 为什么做

- 当前 prompt 允许模型“参考资料不相关就用自己知识回答”，且不要求引用；
- v3 faithfulness 0.24–0.26，回答相关但证据支撑不足；
- 审查 Agent 的 A/B 证明后置重写会伤 correctness；换成**前置约束 + 确定性检查**成本更低。

## 1.1 开关

`CITATION_ENFORCEMENT_ENABLED` 默认 **false**：先做 A/B，达标后再决定是否默认开启。
评测实例设为 true，生产保持关闭直到验证通过。

## 2. 范围

### v1 做

| 项 | 内容 |
|---|---|
| 编号证据 | 检索证据按 `[1]...[n]` 编号，和 references 顺序一致 |
| prompt 约束 | 强证据场景要求“事实性结论必须带 [i]” |
| 确定性检查 | 正则提取引用，校验编号在范围内 |
| 非流式失败处理 | 无有效引用 → 严格 prompt 重生成一次；仍无引用 → 拒答 |
| 流式失败处理 | v1 只做 prompt 约束，不做后置重生成（避免撤回/追加混乱） |
| 观测 | trace `citation:check`：valid / missing / invalid / skipped |
| 评测 | v3 改前/改后：faithfulness、correctness、无引用率 |

### v1 不做

- 不做 claim 级拆句/逐句引用；
- 不做第二个 LLM 判断“引用是否真的支持结论”；
- 不改前端引用面板；
- 不对流式已输出内容做撤回。

## 3. “强证据 + 覆盖”的判定（两步）

只在**既相关、又真的覆盖问题**时要求引用，避免“检索到无关文档却强迫引用”：

1. 机械闸：references 非空，有分数引用 `max(score) >= RAG_MIN_TOP_SCORE`（0.1）；
   文件引用（score=None）不参与；只有文件引用时跳过。
2. 语义闸（参考 MewHelp selfcheck）：LLM 读问题 + 资料，判断资料是否覆盖问题核心；
   - 覆盖 → `citation_required=true`，prompt 加引用规则；
   - 不覆盖 → **不强制引用**，按通用知识正常回答（baby 的产品选择，避免删掉正确答案）；
   - 模型输出容错：允许 ```json 包裹或前后解释，抠第一个 `{` 到最后一个 `}` 解析
     （与 `upload_classify` 同一策略），避免把格式问题记成「不覆盖」；
   - 闸失败/超时 → fail-open，不强制引用。

trace：
- `citation:gate`：`gate_ok / covered / missing / gate_error`：
  - `gate_ok=false` 表示闸自身失败（超时/解析/网络），fail-open 后
    `covered` 同样是 false，必须靠 `gate_error` 区分「闸没跑起来」和「资料不覆盖」；
  - 不用 `ok` 字段：`trace_span` 结束时会把阶段级 `ok` 覆盖成 `True`
    （表示 span 正常结束），语义冲突；
- `citation:check`：`valid / regenerated / refused / not_covered / disabled`。

`GET /api/meta` 暴露 `citation_enforcement_enabled / evidence_gate_model /
evidence_gate_timeout`，让 evalflow 的 run 快照能证明这一轮是否开启引用强制。

### 3.1 为什么不像 MewHelp 那样不覆盖就拒答

MewHelp 是客服政策场景，证据不足时转人工/拒答可接受；
baby 是育儿问答，知识库没写的通用知识（母乳储存时长、1 岁奶量等）仍然有价值。
B3 的目标是“有证据时引用”，不是“没证据就不答”。

## 4. Prompt 变更

`buildPromptTest` 增加 `require_citations: bool`：

- `False`：行为不变；
- `True`：证据用 `【资料 1】...` 编号，并在规则里加：
  - 每个事实性结论后面标 `[1]`；
  - 只使用资料中的数字/剂量/阈值；
  - 资料不足时明确说“资料不足”，不要编造；
  - 不要引用不存在的编号。

## 5. 确定性检查

```python
def extract_citations(answer: str) -> set[int]:
    return {int(m) for m in re.findall(r"\[(\d+)\]", answer)}

def has_valid_citation(answer: str, n_refs: int) -> bool:
    return any(1 <= i <= n_refs for i in extract_citations(answer))
```

- 拒答文案（含“资料不足/无法回答/建议就医”）允许无引用；
- 非流式无引用且非拒答 → 重生成一次（严格 prompt，temperature 0）；
- 仍无引用 → 用 `REFUSAL_TEXT` 替换，meta 标记 `ungrounded=true`。

## 6. 流式

v1 只改 prompt，不做后置检查：

- 理由：流式无法撤回；重生成会再等 10s+，体验差；
- 如果后续要补，可复用 `correction` 事件追加“本回答未引用资料”，但不替换。

## 6.1 语义闸配置

| 配置 | 默认 | 说明 |
|---|---|---|
| `EVIDENCE_GATE_MODEL` | `deepseek-chat` | 非推理模型，避免思维链吃预算 |
| `EVIDENCE_GATE_TIMEOUT` | 3 | 秒；失败按“不覆盖”处理（不强制引用） |

## 7. 验收

| 项 | 标准 |
|---|---|
| 引用率 | 强证据问题上，带有效引用的回答比例 ≥80% |
| faithfulness | 高于基线（v3 0.2567） |
| correctness | 下降 ≤2pt |
| 无引用拒答 | 非流式无引用时，重生成或拒答生效 |
| 跳过 | 无证据/弱证据/文件引用不触发 |
| 测试 | 单测覆盖提取、范围、拒答豁免、重生成、跳过 |

## 8. 风险

- **引用编号错位**：context_docs 与 references 顺序必须一致；需要测试钉住；
- **模型敷衍引用**：只在句末加 `[1]` 但不支持结论；确定性检查查不出，这是 v1 的边界；
- **拒答伤 correctness**：需要 v3 A/B，若掉超过 2pt 就回退为“保留回答 + 标记”；
- **流式不检查**：UI 主路径仍可能无引用，v1 接受，文档写清。

## 9. 待确认

1. 非流式“重生成后仍无引用”是**拒答替换**，还是**保留回答 + 标记**？
2. 流式 v1 只改 prompt、不做后置检查，可以吗？
3. 强证据阈值沿用 `RAG_MIN_TOP_SCORE=0.1` 吗？
