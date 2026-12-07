import re
import subprocess
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request, File, UploadFile, Depends, HTTPException
from datetime import datetime as Datetime
from datetime import timezone

from fastapi.responses import JSONResponse, StreamingResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from app.core.auth import API_KEYS, visitor_user_id, get_current_user_id
from app.core.config import CHAT_RATE_LIMIT, DAILY_COST_LIMIT_YUAN
from app.models.chat import ChatRequest, ChatResponse
from app.services.chat_service import execute_rag_pipeline, execute_rag_stream
from app.services.agent import agent_chat, agent_chat_mcp, mutil_agent_pipeline, react_agent_chat, react_agent_with_reflection, unified_agent
from app.services.agent.mcp_runtime import get_mcp_client
from app.services.upload_service import ALLOWED_EXTENSIONS, process_upload
from app.api.growth import router as growth_router
from app.api.play import router as play_router
from app.api.sessions import router as sessions_router
from app.api.traces import router as traces_router
from app.core.cost_tracker import cost_tracker
from app.core.trace_query import tool_calls_for
from app.core.tracer import new_trace_id, trace_id_var
from app.utils.logger import logger


# trace_id 会写进日志、响应头和数据库：只接受短且安全的字符集。
# 不校验的话，超长 id 会灌进 SQLite，带换行的值在写响应头时直接抛异常。
_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

app = FastAPI()


def _warmup() -> None:
    """启动预热：把冷启动成本从「第一个用户」挪到「服务启动时」。

    实测冷/热差异：
      - Ollama embedding：首次 2.96s → 后续 0.07s
      - jieba 分词器：首次初始化 1.26s
      - Chroma 首次查询也有额外开销
    放在后台线程里做，不阻塞 /api/health，健康检查能立刻通过。
    任何一步失败都只记日志，不影响服务启动。
    """
    try:
        import jieba
        jieba.initialize()
        logger.info("[预热] jieba 完成")
    except Exception as e:
        logger.warning("[预热] jieba 失败：%s", e)

    try:
        from app.services.rag.embedding import get_embedding
        get_embedding("热身")
        logger.info("[预热] embedding 完成")
    except Exception as e:
        logger.warning("[预热] embedding 失败：%s", e)

    try:
        from app.services.rag.retriever import hybrid_search_rrf
        hybrid_search_rrf("热身", top_k=1)
        logger.info("[预热] 检索完成")
    except Exception as e:
        logger.warning("[预热] 检索失败：%s", e)


@app.on_event("startup")
def _on_startup() -> None:
    threading.Thread(target=_warmup, name="warmup", daemon=True).start()

def _client_ip(request: Request) -> str:
    """取真实客户端 IP。

    线上链路是 浏览器 → Caddy → frontend nginx → backend，
    直接读 request.client.host 只会拿到 frontend 容器的内网 IP，
    所有访客会被合并成同一个限流桶。Caddy/nginx 会写 X-Forwarded-For，
    取第一个地址就是真实客户端。

    注意：Caddy 侧应使用 header_up X-Forwarded-For {remote_host} 覆盖客户端
    自带的伪造值；否则第一个地址可能被伪造。
    """
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    return request.headers.get("x-real-ip") or get_remote_address(request)


def _rate_limit_key(request: Request) -> str:
    """限流分桶的键。

    - 带有效 X-API-Key / Bearer：按 user_id 分桶；
    - 没带或无效：按真实客户端 IP 分桶，避免所有访客共用
      dev-key-alice 一个桶。

    注意：这里不能手动调用 get_current_user_id——它是 FastAPI dependency，
    参数默认值是 Header 对象，不是普通字符串。直接解析请求头更安全。
    """
    token = (request.headers.get("x-api-key") or "").strip()
    if not token:
        authorization = request.headers.get("authorization") or ""
        scheme, _, bearer = authorization.partition(" ")
        if scheme.lower() == "bearer":
            token = bearer.strip()

    visitor = visitor_user_id(request.headers.get("x-visitor-id"))

    if token:
        uid = API_KEYS.get(token)
        if uid:
            # dev-key-alice 是公网 demo 的默认身份，按浏览器访客再分桶；
            # Bob 保留为共享演示账号。
            if uid == "user_alice" and visitor:
                return visitor
            return uid

    if visitor:
        return visitor

    return f"ip:{_client_ip(request)}"


# 限流中间件:超限返回 429(对应高并发-题5 恶意请求限流)
# 额度走配置(CHAT_RATE_LIMIT),本地/评测环境可调宽,不改代码。
limiter = Limiter(key_func=_rate_limit_key)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# 公开演示的每日成本熔断：
# 当日估算成本达到 DAILY_COST_LIMIT_YUAN 后，业务接口直接 429，
# 避免被爬虫/陌生人刷爆 DeepSeek 账单。
# 健康检查、meta、成本查询、上传格式说明不消耗 LLM，保持可用。
_BUDGET_EXEMPT_PATHS = {
    "/api/health",
    "/api/meta",
    "/api/admin/cost",
    "/api/upload/formats",
}


@app.middleware("http")
async def budget_guard(request: Request, call_next):
    if (
        DAILY_COST_LIMIT_YUAN > 0
        and request.url.path.startswith("/api/")
        and request.url.path not in _BUDGET_EXEMPT_PATHS
        and cost_tracker.over_budget(DAILY_COST_LIMIT_YUAN)
    ):
        return JSONResponse(
            status_code=429,
            content={
                "detail": "今日演示额度已用完，请明天再试。",
                "limit_yuan": DAILY_COST_LIMIT_YUAN,
                "cost": cost_tracker.get_daily_cost(),
            },
        )
    return await call_next(request)


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    """每次请求一个 trace_id：透传 `X-Trace-Id`，没有就生成，响应头回写。

    写在 budget_guard 之后注册，是中间件栈的最外层 —— 即使预算守卫提前
    返回 429，响应头里也能拿到 trace_id。
    """
    incoming = request.headers.get("X-Trace-Id") or ""
    tid = incoming if _TRACE_ID_RE.match(incoming) else new_trace_id()
    token = trace_id_var.set(tid)
    try:
        response = await call_next(request)
        response.headers["X-Trace-Id"] = tid
        return response
    finally:
        trace_id_var.reset(token)

start_time = Datetime.now()

# 业务子路由（growth / play 模块化路由）
app.include_router(growth_router)
app.include_router(play_router)
app.include_router(sessions_router)
app.include_router(traces_router)

# 服务身份标识。
#
# 为什么值得单独一个常量:多项目并行开发时,端口撞车是必然的,而
# **只返回 {"status": "ok"} 的健康检查无法回答"对面是谁"** —— 任何一个
# FastAPI 服务(比如 evalflow)都会这么答。于是前端静默连到别人的后端时,
# 症状表现为「某些接口 404 / 数据明显不对」,会被误当成业务 bug 查很久。
#
# 带上这个名字之后,scripts/devguard.mjs 能在启动前直接告诉你
# 「8010 上坐的是 evalflow,不是 baby-ai」。改前端端口/代理时**别改这个名字**。
SERVICE_NAME = "baby-ai"


@app.get("/api/health")
async def health_check():
    utc_now = Datetime.now(timezone.utc)
    return {
        "service": SERVICE_NAME,
        "status": "ok",
        "uptime": round((Datetime.now() - start_time).total_seconds(), 2),
        "timestamp": utc_now.isoformat(),
    }


def _git_commit() -> str | None:
    """当前代码版本(短 commit)。取不到返回 None——不编假值。

    为什么重要:检索参数(top_k / alpha / RRF 的 k)是硬编码在函数签名里的,不读 env,
    所以「代码版本」才是检索行为的主要标识。
    """
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parents[2],  # 仓库根
            capture_output=True, text=True, timeout=2,
        )
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None  # 没装 git / 非 git 目录 → 显式 None


def _collection_counts() -> dict:
    """各知识库集合的文档数(数据状态)。集合不存在记 None,整体失败也记 None。"""
    from app.core.config import CHROMA_USER_UPLOAD_COLLECTION, COLLECTION_NAME, SEARCH_COLLECTIONS
    from app.services.rag.embedding import chroma_client

    counts: dict = {}
    for name in [COLLECTION_NAME, *SEARCH_COLLECTIONS, CHROMA_USER_UPLOAD_COLLECTION]:
        try:
            counts[name] = chroma_client.get_collection(name).count()
        except Exception:
            counts[name] = None  # 集合不存在
    return counts


@app.get("/api/meta")
def meta():
    """被测系统状态(EvalFlow 评测平台用):暴露自身版本与配置,让「这次比上次好」可追溯。

    没有这个接口,EvalFlow 只能记到自己那半边——run 之间分数变了也说不清是「改了检索」
    还是「知识库/模型变了」,「回归」就只是一句话而不是结论。

    只读、不含密钥。拿不到的字段显式给 None（并附 *_error），**不用空值假装已知**——
    静默记空比不记更危险:会让人误信这次结果可与历史对比。
    """
    from app.core.config import (
        DEEPSEEK_MODEL,
        OLLAMA_MODEL,
        QUERY_REWRITE_ENABLED,
        RERANKER_URL,
        VERIFIER_ENABLED,
        VERIFIER_MODEL,
        MCP_TOOL_PLANNER_ENABLED,
        TOOL_PLANNER_MODEL,
        CITATION_ENFORCEMENT_ENABLED,
        EVIDENCE_GATE_MODEL,
        EVIDENCE_GATE_TIMEOUT,
        CHILD_CONTEXT_ENABLED,
        CHILD_CONTEXT_MAX_CHILDREN,
    )

    try:
        collections = _collection_counts()
        collections_error = None
    except Exception as e:
        collections, collections_error = None, f"{type(e).__name__}: {e}"

    return {
        "service": "baby-ai",
        "commit": _git_commit(),
        "model": DEEPSEEK_MODEL,
        "embed_model": OLLAMA_MODEL,
        "query_rewrite": QUERY_REWRITE_ENABLED,
        "reranker_url": RERANKER_URL,
        # 评测快照必须能证明「这次到底开没开校验」，否则 A/B 只能靠记忆。
        "verifier_enabled": VERIFIER_ENABLED,
        "verifier_model": VERIFIER_MODEL,
        "mcp_tool_planner_enabled": MCP_TOOL_PLANNER_ENABLED,
        "tool_planner_model": TOOL_PLANNER_MODEL,
        # B3 A/B：同样必须能证明「这一轮到底开没开引用强制」，
        # 否则 run 33 和基线 run 31 的快照完全一样，差异只能靠记忆解释。
        "citation_enforcement_enabled": CITATION_ENFORCEMENT_ENABLED,
        "evidence_gate_model": EVIDENCE_GATE_MODEL,
        "evidence_gate_timeout": EVIDENCE_GATE_TIMEOUT,
        # B2：快照要能证明「这轮有没有注入宝宝档案」
        "child_context_enabled": CHILD_CONTEXT_ENABLED,
        "child_context_max_children": CHILD_CONTEXT_MAX_CHILDREN,
        "collections": collections,
        "collections_error": collections_error,
    }


@app.get("/api/upload/formats")
def upload_formats():
    """上传能力自述：前端据此生成 `<input accept>`，不再自己写死一份。

    为什么需要这个接口：前后端各写一份支持列表**必然**会脱节。实际情况就是
    前端列了 9 种（含 .docx / .png），后端只收 2 种 —— 用户选个 Word 必然撞墙，
    而且撞得毫无提示。让后端说出它到底收什么，前端照着渲染，只留一个真相来源。
    """
    from app.core.config import MAX_FILE_SIZE_MB

    return {
        "extensions": sorted(ALLOWED_EXTENSIONS),
        "maxFileSizeMB": MAX_FILE_SIZE_MB,
    }


# 文件上传：解析 → 清洗 → 分块 → 向量化 → 入库 ChromaDB（供 RAG 检索）
# 返回前端契约（驼峰字段），对齐 client 的 UploadResponse 类型
@app.post("/api/upload")
@limiter.limit("5/minute")
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Depends(get_current_user_id),
):
    result = process_upload(file, user_id)
    return {
        "fileId": result["file_id"],
        "originalName": file.filename,
        "mimeType": file.content_type,
        "size": result["size"],
        "chunksCount": result["chunks_count"],
        # 上传时做的归类，用来在用户提问前就给出"这份文件帮不帮得上忙"的提示。
        # 两者都可能为 None（= 没判出来），前端按"不提示"处理，**不能当成"与育儿无关"**。
        "summary": result.get("summary"),
        "parentingRelated": result.get("parenting_related"),
    }


# 非流式输出
@app.post("/api/chat")
@limiter.limit(CHAT_RATE_LIMIT)
def chat(payload: ChatRequest, request: Request, user_id: str = Depends(get_current_user_id)) -> ChatResponse:
    # 请求级用量：评测要的是「这一轮」的 token，不是全进程日账单。
    cost_tracker.begin_request()
    try:
        result = execute_rag_pipeline(payload.message, payload.session_id, payload.history, user_id, payload.file_id)
    finally:
        usage = cost_tracker.end_request()
    try:
        tools = tool_calls_for(trace_id_var.get())
    except Exception as e:
        # trace 查询失败不能影响正常回答；评测侧最多拿不到工具字段
        logger.warning("[trace] 读取工具调用失败: %s: %s", type(e).__name__, e)
        tools = []
    return ChatResponse(
        answer=result["answer"],
        references=result["references"],
        ungrounded=result.get("ungrounded", False),
        tool_calls=tools,
        usage=usage,
    )


@app.post("/api/chat/stream")
@limiter.limit(CHAT_RATE_LIMIT)
async def chat_stream(chat_req: ChatRequest, request: Request, user_id: str = Depends(get_current_user_id)):       # ← 多一个参数
    return StreamingResponse(
        execute_rag_stream(
            chat_req.message,
            chat_req.session_id,
            chat_req.history,
            request,
            user_id,
            chat_req.file_id,
        ),
        media_type="text/event-stream",
    )


@app.post("/api/agent/chat")
def agent_chat_endpoint(request: ChatRequest):
    answer = agent_chat(request.message)
    return {"answer": answer}


@app.post("/api/agent/react")
def agent_call(request: ChatRequest):
    answer = react_agent_chat(request.message)
    return {"answer": answer}


@app.post("/api/agent/reflect")
def reflect_chat(request: ChatRequest):
    answer = react_agent_with_reflection(request.message)
    return {"answer": answer}


@app.post("/api/agent/mcp")
async def mcp_agent_chat(request: ChatRequest):
    answer = await agent_chat_mcp(request.message, get_mcp_client())
    return {"answer": answer}



@app.post("/api/agent/multi")
def multi_agent_chat(request: ChatRequest):
    result = mutil_agent_pipeline(request.message, request.session_id, request.history)
    return result


@app.post("/api/agent/unified")
async def unified_agent_chat(request: ChatRequest):
    result = unified_agent(
        request.message, request.session_id, request.history, get_mcp_client()
    )
    return result

# 用量信息
@app.get("/api/admin/cost")
def get_cost():
    return cost_tracker.get_daily_cost()