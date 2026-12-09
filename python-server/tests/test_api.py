from fastapi.testclient import TestClient
from app.main import app


client = TestClient(app)

def test_health_check():
    """测试健康检查接口"""
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert "timestamp" in data
    assert "uptime" in data

def test_chat_non_stream():
    """测试非流式聊天接口"""
    response = client.post("/api/chat", json={
        "message": "宝宝发烧怎么办",
        "session_id": "test"
    })
    assert response.status_code == 200
    data = response.json()

    assert "answer" in data
    assert len(data["answer"]) > 0
    assert "references" in data

def test_chat_returns_per_request_usage_and_tools(monkeypatch):
    """评测字段：usage 只算本轮，tool_calls 来自本轮 trace。"""
    import app.main as main
    from app.core.cost_tracker import cost_tracker

    def fake_pipeline(*_args, **_kwargs):
        cost_tracker.record(10, 2)
        return {"answer": "ok", "references": [], "ungrounded": False}

    monkeypatch.setattr(main, "execute_rag_pipeline", fake_pipeline)
    monkeypatch.setattr(
        main, "tool_calls_for", lambda _tid: [{"name": "get_weather", "code": "ok"}]
    )

    response = client.post("/api/chat", json={"message": "你好", "session_id": "usage-1"})
    data = response.json()

    assert data["usage"] == {"prompt_tokens": 10, "completion_tokens": 2}
    assert data["tool_calls"] == [{"name": "get_weather", "code": "ok"}]


def test_chat_empty_message():
    """测试空消息应返回 422"""
    response = client.post("/api/chat", json={
        "message": "",
        "session_id": "test"
    })
    assert response.status_code == 422

    


# ---------- 限流分桶 ----------

def _mk_request(auth: str | None = None):
    from starlette.requests import Request
    headers = [(b"authorization", auth.encode())] if auth else []
    return Request({"type": "http", "headers": headers, "client": ("127.0.0.1", 1234),
                    "method": "POST", "path": "/api/chat"})


def test_rate_limit_key_is_per_user_not_per_ip():
    """限流按「用户」分桶,不按 IP。

    按 IP 会误伤:公司/学校 NAT 后的多个用户共用一个出口 IP、互相抢额度;
    本地开发时全是 127.0.0.1,整台机器共用一个桶。
    """
    from app.main import _rate_limit_key
    alice = _rate_limit_key(_mk_request("Bearer dev-key-alice"))
    bob = _rate_limit_key(_mk_request("Bearer dev-key-bob"))

    assert alice == "user_alice"
    assert bob == "user_bob"
    # 同一台机器(同 IP)的两个用户必须落在不同桶里——这正是本次修复的点
    assert alice != bob


def test_rate_limit_key_falls_back_to_ip_for_anonymous():
    """匿名请求按 IP 兜底:否则所有匿名用户挤一个桶,一个人刷就把别人挡了。"""
    from app.main import _rate_limit_key
    key = _rate_limit_key(_mk_request())
    assert key.startswith("ip:")


# ---------- trace_id 贯穿 ----------
def test_trace_id_is_echoed_in_header():
    """请求头带 trace_id 时原样回写；不带时服务端生成一个。"""
    response = client.get("/api/health", headers={"X-Trace-Id": "trace-test"})
    assert response.headers["X-Trace-Id"] == "trace-test"

    generated = client.get("/api/health")
    assert generated.headers.get("X-Trace-Id")


def test_invalid_trace_id_is_replaced():
    """超长/非法 trace id 不落库、不回写，换成服务端生成的。"""
    bad = "x" * 80
    response = client.get("/api/health", headers={"X-Trace-Id": bad})

    assert response.headers["X-Trace-Id"] != bad
    assert len(response.headers["X-Trace-Id"]) == 16


def test_meta_exposes_verifier_state():
    """evalflow 的 run 快照要能证明这次是否开了校验。"""
    data = client.get("/api/meta").json()
    assert "verifier_enabled" in data
    assert "verifier_model" in data


def test_meta_exposes_citation_state():
    """B3 A/B 同理：快照必须能区分「开/关引用强制」，以及闸用哪个模型、多久超时。"""
    data = client.get("/api/meta").json()
    assert "citation_enforcement_enabled" in data
    assert "evidence_gate_model" in data
    assert "evidence_gate_timeout" in data


def test_meta_exposes_child_context_state():
    """B2：快照要能证明这轮有没有注入宝宝档案。"""
    data = client.get("/api/meta").json()
    assert "child_context_enabled" in data
    assert "child_context_max_children" in data
