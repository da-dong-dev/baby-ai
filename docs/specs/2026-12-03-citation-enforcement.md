# Spec：引用强制与无引用拒答（B3）

> 2026-12-03。状态：**A/B 通过，默认开启**（2026-12-04，结果见 §10）。
> 目标：用确定性规则要求回答引用检索证据；不引入第二个 LLM 判官。
> 背景：V7 证明“生成后 LLM 校验”负收益；faithfulness 低的问题仍在，但解决方式改成
> 「prompt 要求引用 + 代码检查引用」。

---

## 1. 为什么做

- 当前 prompt 允许模型“参考资料不相关就用自己知识回答”，且不要求引用；
- v3 faithfulness 0.24–0.26，回答相关但证据支撑不足；
- 审查 Agent 的 A/B 证明后置重写会伤 correctness；换成**前置约束 + 确定性检查**成本更低。

## 1.1 开关

`CITATION_ENFORCEMENT_ENABLED` 初始默认 **false**，完成两轮 A/B 后（2026-12-04）
改为默认 **true**；需要回退时设 false，无需改代码。详见 §10。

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
- 不改前端引用面板的数据契约/布局；
- 不对流式已输出内容做撤回。

> 2026-12-04 前端补充：正文 `[n]` 做成可点击引用胶囊，弹层显示来源摘要
> （不改 API / 面板数据契约），见 §11。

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

| 项 | 标准 | 结果（2026-12-04，两轮均值） |
|---|---|---|
| 引用率 | 强证据问题上，带有效引用的回答比例 ≥80% | 14/15（93.3%；另 1 条拒答豁免） |
| faithfulness | 高于基线 | 0.2650 → 0.4067（**+0.1417**） |
| correctness | 两轮均值下降 ≤1pt | 0.9900 → 0.9825（**−0.0075**） |
| 无引用拒答 | 非流式无引用时，重生成或拒答生效 | 未触发 `regenerated/refused` |
| 跳过 | 无证据/弱证据/文件引用不触发 | `covered=false` 的 15 条均不强制 |
| 测试 | 单测覆盖提取、范围、拒答豁免、重生成、跳过 | 231 passed |

## 8. 风险

- **引用编号错位**：context_docs 与 references 顺序必须一致；需要测试钉住；
- **模型敷衍引用**：只在句末加 `[1]` 但不支持结论；确定性检查查不出，这是 v1 的边界；
- **拒答伤 correctness**：需要 v3 A/B，若掉超过 2pt 就回退为“保留回答 + 标记”；
- **流式不检查**：UI 主路径仍可能无引用，v1 接受，文档写清。

## 9. 已确认（实现按此落地）

1. 非流式“重生成后仍无引用”用**拒答替换**，`ungrounded=true`；
2. 流式 v1 只改 prompt、不做后置检查；
3. 强证据阈值沿用 `RAG_MIN_TOP_SCORE=0.1`。

---

## 10. A/B 结果（2026-12-04）

条件：dataset 8（25 条），`CHAT_TEMPERATURE=0`，MCP 工具开启；两次 run 之间
`--force-recreate backend` 清掉 5 分钟回答缓存。基线 `false`（run 33/35），
对照 `true`（run 34/36，`EVIDENCE_GATE_MODEL=deepseek-chat`、timeout=3）。

| 指标 | 基线均值 | 对照均值 | 变化 | 门槛 | 结论 |
|---|---|---|---|---|---|
| faithfulness | 0.2650 | 0.4067 | **+0.1417** | +0.05 | 过 |
| answer_correctness | 0.9900 | 0.9825 | **−0.0075** | ≥−0.01 | 过 |
| answer_relevance | 0.9650 | 0.9575 | −0.0075 | — | — |
| rejection | 1.0 | 1.0 | 0 | — | — |
| P50 | 29.4s | 30.5s | +1.1s | — | 预期内 |

闸与引用（两次对照合计）：

- `citation:gate` 30 条，`gate_ok` **30/30 True**，无超时/解析失败；
- `covered=true` 15 条、`false` 15 条，`missing` 均非空；
- `citation:check`：`valid 14`、`refusal_exempt 1`、`not_covered 35`，
  没有 `regenerated/refused` —— prompt 约束本身够用，后置重生成未触发；
- 强证据问题有效引用率 14/15 = **93.3%**。

逐题归因：

- 基线自身在 0.985–0.995、faithfulness 0.2533–0.2767 之间波动，单轮差异不可直接当因果；
- 旧一轮里“睡枕头”题因证据冲突从 1.0 掉到 0.9（引用锚到“3 个月用枕头”的资料），
  run 36 未复现（同样带引用，主动写“1 岁后再考虑”，correctness 1.0）；
- 归因到引用强制的稳定 correctness 损失未观察到，观测到的差异以生成/裁判波动为主。

已知边界（不阻塞上线，v2 可做）：

- 语义闸只判“覆盖”，不判“资料之间是否矛盾/是否权威”。资料自相矛盾时，引用可能锚到
  其中一条（如睡枕头的 3 个月 vs 1 岁后）；
- `is_refusal` 用关键词「建议就医/建议咨询」豁免，会把含“什么时候去医院”小节的正常
  五段式回答也豁免掉（两轮共 1 条）。

结论：两轮均值达标，`CITATION_ENFORCEMENT_ENABLED` 默认改为 **true**；保留开关以便回退。

## 11. 前端可交互引用（2026-12-04）

问题：正文只显示裸 `[1]`，一般用户不知道它对应右侧「引用来源」里的编号，
看不出引用功能的作用。

实现：

- `client/src/utils/remarkCitations.ts`：在 mdast 的文本节点里把 `[n]` 转成
  `#ref-n` 链接；代码块 / 行内代码不处理；
- `MessageBubble`：把链接渲染成引用胶囊；悬停/点击弹层显示第 n 条的标题和摘要，
  「查看全部来源」把右侧面板切到这条回答；
- 消息操作行增加提示「回答里的 [1] 是来源编号，点一下看原文」；
- 「引用 N 条」再点一次取消选中，面板回到最新一轮（显式选中才高亮）；
- 不改后端 API、不改 `ReferencePanel` 的数据契约；编号仍与 references 顺序一致。
