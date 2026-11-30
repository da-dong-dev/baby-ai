# CLAUDE.md — Baby AI

育儿 RAG 助手。当前主后端是 `python-server/`（FastAPI），`server/` 是旧版 Express，仅作对照。

## 目录

- `python-server/`：FastAPI 后端（8010），检索、精排、SSE、评测脚本
- `reranker/`：BGE Reranker 服务（8011，FlagEmbedding）
- `client/`：React 18 + Vite（5180）
- `server/`：旧版 Express 后端（8020），不新增功能
- `python-server/scripts/`：灌库、评测数据脚本
- `knowledge_base/`：原始语料与灌库输入

## 常用命令

```bash
cd python-server && uvicorn app.main:app --reload --port 8010
cd reranker && uvicorn server:app --host 0.0.0.0 --port 8011
npm run dev            # 前端 5180
docker compose -f docker-compose.server.yml up -d --build backend
docker compose -f docker-compose.server.yml up -d --force-recreate reranker
```

## 规则

1. **依赖锁死**：`FlagEmbedding==1.3.5`、`transformers==4.44.2`、`torch==2.5.1`。
   放开版本会拉到不兼容组合，BGE 静默降级，性能与质量都不可复现。
2. 改 `RERANK_MAX_CHARS`、候选数、rerank 模型前，必须先跑评测对比，不能凭感觉。
   当前 200 字是实测拐点：39s→19s，150 字开始伤排序。
3. 改 prompt、检索、精排后，用 EvalFlow 跑回归；数字要有出处，不要口头估算。
4. `.env` 改动后必须 `--force-recreate`，`restart` 不重读配置。
5. 不要自动 commit，提交由用户明确指示。

## 已知坑

- 灌库后 **BM25 不会自动刷新**：它启动时加载进内存，必须重启 backend。
- Chroma 数据目录是 `/data`，挂错路径会导致“灌了但搜不到”。
- 空回答和兜底文案不进缓存、不落会话历史，否则同一问题会持续报错。
- 精排服务冷启动要预热；`reranker/server.py` 启动时会自动跑一次小请求。
