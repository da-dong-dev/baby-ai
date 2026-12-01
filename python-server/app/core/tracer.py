"""调用链 span 落库（对齐 OpenTelemetry 的 span 模型）。

和 ecom 的 `tracer.py` 同一个结构，只是 baby 用的是 sqlite3 而不是 SQLAlchemy：

| 字段 | 含义 |
|---|---|
| `trace_id` | 一次请求的 id，入口中间件生成或透传 `X-Trace-Id` |
| `span_id` | 一个阶段/工具调用的 id |
| `parent_span_id` | 父 span，当前留空，将来做树形再用 |
| `name` | `intent:classify` / `retrieval:hybrid` / `generate:llm` 等 |
| `start_at` / `end_at` | ISO UTC；`end_at` 为 NULL 表示未结束 |
| `attrs` | JSON：耗时、参数摘要、错误码、命中数 |

**写失败不影响主流程**：追踪是观测手段，不是业务依赖。数据库写不进去时
宁可丢一条 span，也不能让用户这轮对话失败。
"""
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Iterator, Optional

from app.core.config import SESSION_DB_PATH
from app.utils.logger import logger

trace_id_var: ContextVar[str] = ContextVar("trace_id", default="-")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS trace_span (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id       TEXT NOT NULL,
    span_id        TEXT NOT NULL,
    parent_span_id TEXT,
    name           TEXT NOT NULL,
    start_at       TEXT NOT NULL,
    end_at         TEXT,
    attrs          TEXT
);

CREATE INDEX IF NOT EXISTS idx_trace_span_trace
    ON trace_span (trace_id, start_at);
"""


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def connect() -> sqlite3.Connection:
    parent = os.path.dirname(SESSION_DB_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(SESSION_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def record_span(
    name: str,
    *,
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    attrs: Optional[dict] = None,
    trace_id: Optional[str] = None,
    parent_span_id: Optional[str] = None,
) -> None:
    """写一行 span；没有 trace_id 或写库失败都只跳过/记日志。"""
    tid = trace_id or trace_id_var.get()
    if not tid or tid == "-":
        return

    started = start_at or _now()
    ended = end_at or _now()
    try:
        conn = connect()
        try:
            conn.execute(
                """
                INSERT INTO trace_span
                    (trace_id, span_id, parent_span_id, name, start_at, end_at, attrs)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    uuid.uuid4().hex[:16],
                    parent_span_id,
                    name,
                    started.isoformat(),
                    ended.isoformat(),
                    json.dumps(attrs, ensure_ascii=False) if attrs else None,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.warning("[trace] 写入 span 失败 name=%s: %s", name, e)


@contextmanager
def trace_span(name: str, **attrs) -> Iterator[dict]:
    """`with trace_span("retrieval:hybrid", top_k=20) as stage: ...`。

    - 进入时的 attrs 是静态参数；
    - yield 一个 dict，阶段内才知道的结果（命中数、意图）往里塞；
    - 异常也会落一条 span，带 `ok=false` 和异常类型，再把异常抛回去。

    **失败请求最需要 trace**：只在成功时记录的埋点，恰恰看不到出问题的阶段。
    """
    started = _now()
    stage_attrs: dict = {}
    try:
        yield stage_attrs
    # 用 BaseException 而不是 Exception：流式生成被客户端取消时抛的是
    # GeneratorExit / CancelledError，它们不是 Exception —— 只抓 Exception
    # 会让「用户中途停止」这一类请求一条 span 都没有。
    except BaseException as exc:
        record_span(
            name,
            start_at=started,
            end_at=_now(),
            attrs={**attrs, **stage_attrs, "ok": False, "error": type(exc).__name__},
        )
        raise
    record_span(
        name,
        start_at=started,
        end_at=_now(),
        attrs={**attrs, **stage_attrs, "ok": True},
    )
