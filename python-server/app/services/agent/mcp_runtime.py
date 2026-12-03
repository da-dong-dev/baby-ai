"""MCP 连接单例：主聊天和 /api/agent/* 共用同一个 stdio 连接。

为什么需要单例：
- MCPClient 每次 connect_sync 都会起一个后台线程 + 子进程；
- 主聊天是高频路径，每轮新建连接会泄漏线程/进程；
- 因此这里做惰性初始化，并用锁防止并发重复连接。
"""
import os
import threading
from pathlib import Path

from app.core.config import GROWTH_DB_PATH
from app.services.agent.mcp_client import MCPClient
from app.utils.logger import logger

def _resolve_server_script() -> Path:
    """源码运行和容器运行的最后一级目录不同，按候选路径找。

    - 源码：baby-ai/python-server/app/... -> parents[4] = baby-ai
    - 容器：/app/app/...            -> parents[3] = /app（compose 把 mcp-server 挂到这里）
    - 也允许用 MCP_SERVER_SCRIPT 显式覆盖。
    """
    explicit = os.getenv("MCP_SERVER_SCRIPT")
    if explicit:
        return Path(explicit)

    here = Path(__file__).resolve()
    candidates = [
        here.parents[4] / "mcp-server" / "weather_server.py",
        here.parents[3] / "mcp-server" / "weather_server.py",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


MCP_SERVER_SCRIPT = _resolve_server_script()

_client: MCPClient | None = None
_lock = threading.Lock()


def get_mcp_client() -> MCPClient:
    """返回已连接的 MCP client；首次调用时启动子进程。

    失败会抛异常，由调用方降级（主链路不能因为工具挂了而不回答）。
    """
    global _client
    if _client is not None and getattr(_client, "session", None) is not None:
        return _client

    with _lock:
        if _client is not None and getattr(_client, "session", None) is not None:
            return _client

        logger.info("[MCP] 初始化主链路连接: %s", MCP_SERVER_SCRIPT)
        client = MCPClient()
        client.connect_sync(
            str(MCP_SERVER_SCRIPT),
            env={"GROWTH_DB_PATH": os.path.abspath(GROWTH_DB_PATH)},
        )
        _client = client
        return client
