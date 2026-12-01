"""全局夹具：所有测试都不写真实 `data/sessions.db`。

会话历史、摘要、trace_span 都落在同一个 SQLite 文件里。以前只有部分测试自己
打补丁，于是接口测试每发一个请求就往演示库里加一条 span —— 测试跑得越多，
本地演示库越脏。这里统一指到 `tmp_path`，各测试要更强的隔离再自行覆盖。
"""
import pytest

from app.core import tracer
from app.services.pipeline import session


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    path = str(tmp_path / "sessions.db")
    monkeypatch.setattr(session, "SESSION_DB_PATH", path)
    monkeypatch.setattr(tracer, "SESSION_DB_PATH", path)
