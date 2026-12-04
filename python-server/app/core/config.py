import os
from pathlib import Path
from dotenv import load_dotenv

# 加载环境变量。
#
# ⚠️ 这里**显式指定仓库根目录的 .env**，不要改回裸的 `load_dotenv()`。
#
# 裸调用读的是「进程当前工作目录」下的 .env，于是同一份配置
# 从仓库根启动就读根 .env、从 python-server/ 启动就读 python-server/.env ——
# 而这两份文件内容并不一样（甚至各有一套 CHROMA_* 命名：根用 CHROMA_URL，
# 这里用 CHROMA_HOST + CHROMA_PORT）。改了配置却没生效，通常就是这么来的。
# 已经把两份合并成根目录这一份，并在代码里把路径钉死。
#
# 注：容器里运行时仓库根的 .env 不存在，load_dotenv 会静默跳过，
# 配置由 docker compose 的 environment 提供 —— 行为不受影响。
load_dotenv(Path(__file__).resolve().parents[3] / ".env")

# 获取DeepSeek相关环境变量
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
# 生成温度：默认 0.7 保持不变；评测实例设 0，避免两次 run 的差异被采样噪声污染。
CHAT_TEMPERATURE = float(os.getenv("CHAT_TEMPERATURE", "0.7"))


# 获取CHROMA相关环境变量
CHROMA_HOST = os.getenv("CHROMA_HOST", "localhost")
CHROMA_PORT = os.getenv("CHROMA_PORT", "8000")
COLLECTION_NAME = os.getenv("CHROMA_COLLECTION", "rag_docs")
SEARCH_COLLECTIONS = os.getenv("CHROMA_SEARCH_COLLECTIONS", "rag_samples,rag_medical").split(",")
CHROMA_USER_UPLOAD_COLLECTION = os.getenv("CHROMA_USER_UPLOAD_COLLECTION", "rag_user_uploads")

# 获取OLLAMA的相关环境变量配置
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "localhost")
OLLAMA_PORT = os.getenv("OLLAMA_PORT", "11434")
OLLAMA_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "bge-m3")

QUERY_REWRITE_ENABLED = os.getenv("QUERY_REWRITE_ENABLED", "").lower() in ["true", "1", "yes"]

RERANKER_URL = os.getenv("RERANKER_URL", "http://127.0.0.1:8011/rerank")

# 精排成本控制：耗时主要取决于候选数（每条约 1.35s，4 线程 CPU）。
# 候选从 10 降到 6 会让 hit@k 从 0.8 掉到 0.6（评测实测），所以保持 10。
RERANK_CANDIDATES = int(os.getenv("RERANK_CANDIDATES", "10"))
RERANK_TOP_K = int(os.getenv("RERANK_TOP_K", "5"))


# ---------- LLM 调用加固（超时 / 熔断 / 备用模型） ----------

# LLM 单次调用超时（秒），防止无限等待
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "60"))

# 熔断器参数
BREAKER_FAILURE_THRESHOLD = int(os.getenv("BREAKER_FAILURE_THRESHOLD", "5"))
BREAKER_OPEN_TIMEOUT = int(os.getenv("BREAKER_OPEN_TIMEOUT", "30"))

# 备用模型（留空位：配置了 FALLBACK_API_KEY 才启用真实切换，否则走降级兜底文案）
FALLBACK_API_KEY = os.getenv("FALLBACK_API_KEY")
FALLBACK_BASE_URL = os.getenv("FALLBACK_BASE_URL")
FALLBACK_MODEL = os.getenv("FALLBACK_MODEL")


# ---------- 缓存（高并发四件套 §4） ----------
# 检索结果 / 常见问题答案的进程内缓存，TTL 秒数 + 最大条目数
RAG_CACHE_TTL = int(os.getenv("RAG_CACHE_TTL", "300"))
RAG_CACHE_MAXSIZE = int(os.getenv("RAG_CACHE_MAXSIZE", "512"))


# ---------- growth 成长记录存储（SQLite） ----------
# 宝宝档案 + 成长记录的持久化路径（SQLite 单文件，替代原 Express 的 JSON 文件方案）
GROWTH_DB_PATH = os.getenv("GROWTH_DB_PATH", "data/growth.db")

# ---------- 会话历史存储（SQLite） ----------
# 对话历史的持久化路径（从内存 dict 落盘，服务重启不丢）
SESSION_DB_PATH = os.getenv("SESSION_DB_PATH", "data/sessions.db")

# ---------- 上传文件元信息存储（SQLite） ----------
# 上传时对文件做的归类结果（摘要 + 是否育儿相关）落盘，供意图门控在之后每一轮
# 对话里复用。**不随消息回传前端**：那等于信任客户端，按 file_id 服务端查更稳。
UPLOAD_DB_PATH = os.getenv("UPLOAD_DB_PATH", "data/uploads.db")

# ---------- 引用强制（B3） ----------
# 默认开启：2026-12-04 两轮 A/B 通过（correctness 均值 −0.0075，在 1pt 容忍内；
# faithfulness +0.1417）。回退时设 false，无需改代码。
CITATION_ENFORCEMENT_ENABLED = os.getenv("CITATION_ENFORCEMENT_ENABLED", "true").strip().lower() in (
    "1",
    "true",
    "yes",
)
# 生成前语义证据闸：用非推理模型判断资料是否覆盖问题
EVIDENCE_GATE_MODEL = os.getenv("EVIDENCE_GATE_MODEL", "deepseek-chat")
EVIDENCE_GATE_TIMEOUT = float(os.getenv("EVIDENCE_GATE_TIMEOUT", "3"))

# ---------- 宝宝档案注入主聊天（B2） ----------
# 默认开启：按 user_id 注入用户录入的宝宝档案 + 最近一条成长记录。
# 没有档案的用户完全不受影响；回退时设 false。
CHILD_CONTEXT_ENABLED = os.getenv("CHILD_CONTEXT_ENABLED", "true").strip().lower() in (
    "1",
    "true",
    "yes",
)
# 一次最多注入几个宝宝；超出只列前 N 个（按最近记录日期排序）
CHILD_CONTEXT_MAX_CHILDREN = int(os.getenv("CHILD_CONTEXT_MAX_CHILDREN", "3"))

# ---------- MCP 主聊天工具（模型自主选择） ----------
# 默认关闭：开启后 gate 命中的问题会多一次 tool_planner LLM 调用。
MCP_TOOL_PLANNER_ENABLED = os.getenv("MCP_TOOL_PLANNER_ENABLED", "false").strip().lower() in (
    "1",
    "true",
    "yes",
)
# 工具决策用非推理模型：只输出 tool_call，不需要思维链，首字更快。
TOOL_PLANNER_MODEL = os.getenv("TOOL_PLANNER_MODEL", "deepseek-chat")
TOOL_PLANNER_TIMEOUT = float(os.getenv("TOOL_PLANNER_TIMEOUT", "8"))
MCP_TOOL_TIMEOUT = float(os.getenv("MCP_TOOL_TIMEOUT", "5"))
MCP_TOOL_MAX_CALLS = int(os.getenv("MCP_TOOL_MAX_CALLS", "1"))

# ---------- 答案审查（生成 → 校验 → 修正） ----------
# 主聊天链路默认不跑：每轮多一次 LLM 调用，公网 demo 成本/延迟不可控。
# 评测实例、需要演示「生成-校验」闭环时再打开。
VERIFIER_ENABLED = os.getenv("VERIFIER_ENABLED", "false").strip().lower() in (
    "1",
    "true",
    "yes",
)
VERIFIER_TIMEOUT = float(os.getenv("VERIFIER_TIMEOUT", "15"))     # 秒；超时按通过处理
VERIFIER_LOW_SCORE = float(os.getenv("VERIFIER_LOW_SCORE", "0.3"))  # top1 低于此值触发
VERIFIER_LONG_ANSWER_CHARS = int(os.getenv("VERIFIER_LONG_ANSWER_CHARS", "200"))
VERIFIER_MAX_UNSUPPORTED = int(os.getenv("VERIFIER_MAX_UNSUPPORTED", "3"))
# 推理模型的思维链和正文共用 max_tokens。500 时 content 恒为空，
# 校验会静默 fail-open（见 docs/pitfalls/reasoning-model-budget.md）。
VERIFIER_MAX_TOKENS = int(os.getenv("VERIFIER_MAX_TOKENS", "4096"))
# 校验单独用非推理模型：推理模型 4k 预算 + 5s 超时会互相打架。
# 不配置时沿用主模型（此时建议把 VERIFIER_TIMEOUT 调到 20 左右）。
VERIFIER_MODEL = os.getenv("VERIFIER_MODEL", DEEPSEEK_MODEL)
VERIFIER_SUPPLEMENT_MAX_TOKENS = int(
    os.getenv("VERIFIER_SUPPLEMENT_MAX_TOKENS", "2048")
)

# ---------- trace 查询 API ----------
# 内部排障接口，默认关闭。打开后 `GET /api/traces/{trace_id}` 可读调用链；
# 关闭时统一 404，避免把内部节点名、耗时暴露给公网。
TRACE_API_ENABLED = os.getenv("ENABLE_TRACE_API", "false").strip().lower() in (
    "1",
    "true",
    "yes",
)

# 单个上传文件的大小上限（MB）。
# 之前这个值只写在 .env.example 里，**代码里没有任何地方读它** —— 也就是说这个限制
# 从来没生效过：传一个 500MB 的 PDF 会被整个读进内存。
MAX_FILE_SIZE_MB = int(os.getenv("MAX_FILE_SIZE_MB", "10"))

# ---------- 接口限流 ----------
# 聊天端点的限流额度。**维度按用户(不是 IP)**，见 main.py 的 _rate_limit_key。
# 抽成配置是为了能按环境调：本地/评测可以调宽，线上保持默认。
CHAT_RATE_LIMIT = os.getenv("CHAT_RATE_LIMIT", "10/minute")

# ---------- 公开演示的每日成本熔断 ----------
# 当日估算成本达到该金额后，/api/* 业务请求返回 429。
# 0 = 不限制；公开演示建议 5–10 元，配合独立的 DeepSeek key 消费限额。
DAILY_COST_LIMIT_YUAN = float(os.getenv("DAILY_COST_LIMIT_YUAN", "5"))
