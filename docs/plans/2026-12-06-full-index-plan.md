# Plan：全量/增量索引（B4）

> 对应 spec：`docs/specs/2026-12-06-full-index.md`

## Task 1：脚本与配置

- [x] `scripts/ingest_full.py`：批量 embedding、checkpoint、幂等 upsert、失败隔离；
- [x] `docker-compose.server.yml`：chroma/backend 内存 2g；ingest 挂载 `python-server/data`；
- [x] `--limit/--restart/--resume/--dry-run`；
- [x] 失败跳过 + `ingest_failed.jsonl` + `ingest_summary.json`；
- [ ] 直接全量后台跑数（凌晨），checkpoint 续跑；
- [ ] 重启 backend，确认 BM25 全量加载；
- [ ] v3/回归集对比。

## Task 2：验证

- [ ] `rag_medical` count 约 81,656；
- [ ] 同 ID 重复执行 count 不增长；
- [ ] v3 faithfulness / context_recall / recall 对比；
- [ ] 记录耗时、失败率、内存峰值，写回 spec。

## 命令（服务器）

```bash
# 1) 部署分支与配置
cd /opt/apps/baby-ai
git fetch origin && git checkout feat/full-index && git pull --ff-only
docker compose -f docker-compose.server.yml up -d --force-recreate chroma backend
docker compose -f docker-compose.server.yml stop reranker

# 2) 全量（凌晨后台；首次用 --restart 重置 checkpoint）
nohup docker compose -f docker-compose.server.yml --profile ingest run --rm ingest \
  python scripts/ingest_full.py --restart --batch-size 16 \
  > python-server/logs/ingest_full.log 2>&1 &

# 4) 进度
tail -f python-server/logs/ingest_full.log

# 5) 灌完：重启 backend（BM25）+ 起 reranker
docker compose -f docker-compose.server.yml up -d --force-recreate backend frontend
docker compose -f docker-compose.server.yml start reranker
```

## 工期

- 试点 + 全量跑数：约 12–20 小时（批量 embedding 视实测速率）；
- 验证/对比：0.5 天。
