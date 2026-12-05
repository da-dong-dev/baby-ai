# Spec：全量/增量索引（B4）

> 2026-12-06。状态：待实施（脚本已写，待服务器跑数）。
> 背景：语料 101,602 行，当前只索引 3,004 条（3%），v3 faithfulness 低的根因。

## 1. 范围

- 把 CSV 中通过质量过滤的问答全部灌入 `rag_medical`；
- 实测有效记录 **81,656 条**（问题 ≥10 字、回答 ≥20 字、排除成人/非儿科关键词）；
- 不重跑已有 3,004 条也没关系：内容哈希 ID + upsert，重复执行只会覆盖同一条。

## 2. 管道

`python-server/scripts/ingest_full.py`：

| 能力 | 做法 |
|---|---|
| 批量 embedding | Ollama `/api/embed` 的 `input` 列表，默认 16 条/批；失败重试 2 次，再逐条降级 |
| 断点续跑 | 每批成功写 `/app/data/ingest_checkpoint.json`（原子替换），`--resume` 从下一行继续 |
| 幂等 | `med_<sha1(department\|title\|question)[:16]>` + Chroma `upsert` |
| 失败隔离 | 单条 embedding/upsert 失败跳过并写 `ingest_failed.jsonl`（含原因），不阻塞全量 |
| 汇总 | 每批更新 `ingest_summary.json`，记录成功/失败/进度/耗时/失败文件 |
| 观测 | 每批打印成功/失败/速率/ETA |
| 试水 | `--limit N --restart --checkpoint /app/data/ingest_pilot.json` |

## 3. 资源

| 项 | 估算 |
|---|---|
| 向量 + 文档 + HNSW | 约 1–2GB RAM，1–2GB 磁盘 |
| 后端 BM25（8 万条分词） | 约 0.8–1.2GB RAM |
| compose 调整 | `chroma mem_limit 512m → 2g`；`backend 1g → 2g`；ingest 挂载 `python-server/data` 存 checkpoint |
| 运行期 | 分批跑；灌库时停 `reranker`（4g），灌完重启 backend 让 BM25 重建 |

## 4. 验收

- checkpoint 可续跑，中断后不重复入库；
- `rag_medical` 文档数从 3,004 增到约 81,656（允许少量过滤/失败差异）；
- 同一 ID 重复执行 count 不增长；
- 重启 backend 后 BM25 能加载全量，首个查询不 OOM；
- 用 v3/回归集对比 recall、context_recall、faithfulness。
