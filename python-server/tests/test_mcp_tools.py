"""MCP 主聊天工具：gate、planner、executor、prompt 注入。"""
from types import SimpleNamespace

import pytest

from app.services.mcp_planner import tool_executor, tool_gate, tool_planner
from app.services.mcp_planner.tool_planner import ToolPlan


# ---------- gate ----------

def test_gate_growth_variants():
    assert tool_gate.should_plan_tools("我家宝宝最近身高体重怎么样", "general", True) == (True, "growth")
    assert tool_gate.should_plan_tools("我娃多高了", "general", True) == (True, "growth")
    assert tool_gate.should_plan_tools("宝宝发育正常吗", "general", True) == (True, "growth")


def test_gate_baby_data_fallback():
    assert tool_gate.should_plan_tools("宝宝最近怎么样", "general", True) == (True, "baby_data")


def test_gate_weather_requires_city():
    assert tool_gate.should_plan_tools("明天北京天气怎么样", "general", False) == (True, "weather")
    assert tool_gate.should_plan_tools("明天天气怎么样", "general", False) == (False, "low_signal")


def test_gate_skips_plain_and_special_intents():
    assert tool_gate.should_plan_tools("宝宝发烧怎么办", "illness", True) == (False, "low_signal")
    assert tool_gate.should_plan_tools("今天心情不好", "general", True) == (False, "low_signal")
    assert tool_gate.should_plan_tools("", "general", True) == (False, "empty")
    assert tool_gate.should_plan_tools("宝宝身高", "off_topic", True) == (False, "off_topic")
    assert tool_gate.should_plan_tools("宝宝误吞电池", "emergency", True) == (False, "emergency")


def test_gate_growth_without_child_data_skips():
    assert tool_gate.should_plan_tools("宝宝身高标准是多少", "general", False) == (False, "low_signal")


# ---------- planner ----------

def _call(name: str, args: str):
    return SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name=name, arguments=args),
    )


def _patch_completion(monkeypatch, *, calls=None, error=None):
    seen: dict = {}

    def fake(**kwargs):
        seen["kwargs"] = kwargs
        if error:
            raise error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=calls or []))]
        )

    monkeypatch.setattr("app.services.llm.create_completion", fake)
    return seen


def test_planner_returns_tool_plan(monkeypatch):
    seen = _patch_completion(
        monkeypatch,
        calls=[_call("get_growth_snapshot", '{"child_id": "c1"}')],
    )

    plan = tool_planner.plan_tools("我家宝宝身高")

    assert plan == ToolPlan(name="get_growth_snapshot", args={"child_id": "c1"}, raw='{"child_id": "c1"}')
    assert seen["kwargs"]["temperature"] == 0
    assert seen["kwargs"]["tools"] == tool_planner.TOOL_SCHEMAS


def test_planner_without_tool_call(monkeypatch):
    _patch_completion(monkeypatch, calls=[])
    assert tool_planner.plan_tools("你好") is None


def test_planner_failure_returns_none(monkeypatch):
    _patch_completion(monkeypatch, error=TimeoutError("timeout"))
    assert tool_planner.plan_tools("我家宝宝身高") is None


# ---------- executor ----------

def _fake_client(monkeypatch, text='{"children": []}', error=None):
    seen: dict = {}

    class FakeClient:
        def call_tool(self, name, args, timeout=30):
            seen["name"] = name
            seen["args"] = args
            if error:
                raise error
            return text

    monkeypatch.setattr(
        "app.services.agent.mcp_runtime.get_mcp_client", lambda: FakeClient()
    )
    return seen


def test_executor_injects_user_id_and_drops_model_supplied(monkeypatch):
    seen = _fake_client(monkeypatch, text='{"children": [{"name": "小元宝"}]}')
    monkeypatch.setattr(tool_executor.growth_store, "get_child", lambda u, c: object())

    result = tool_executor.execute_tool(
        ToolPlan(name="get_growth_snapshot", args={"child_id": "c1", "user_id": "u2"}),
        user_id="u1",
    )

    assert result.ok is True
    assert seen["args"] == {"user_id": "u1", "child_id": "c1"}


def test_executor_rejects_other_users_child(monkeypatch):
    _fake_client(monkeypatch)
    monkeypatch.setattr(tool_executor.growth_store, "get_child", lambda u, c: None)

    result = tool_executor.execute_tool(
        ToolPlan(name="get_growth_snapshot", args={"child_id": "c2"}),
        user_id="u1",
    )

    assert result.ok is False
    assert result.code == "not_found"


def test_executor_rejects_unknown_tool(monkeypatch):
    _fake_client(monkeypatch)
    result = tool_executor.execute_tool(ToolPlan(name="submit_refund", args={}), user_id="u1")
    assert result.code == "unknown_tool"


def test_executor_validates_weather_args(monkeypatch):
    _fake_client(monkeypatch)
    assert tool_executor.execute_tool(
        ToolPlan(name="get_weather", args={}), user_id="u1"
    ).code == "invalid_arg"
    assert tool_executor.execute_tool(
        ToolPlan(name="get_weather", args={"city": "北京", "date": "大后天"}), user_id="u1"
    ).code == "invalid_arg"


def test_executor_mcp_failure_is_degraded(monkeypatch):
    _fake_client(monkeypatch, error=TimeoutError("mcp timeout"))
    result = tool_executor.execute_tool(
        ToolPlan(name="get_weather", args={"city": "北京"}), user_id="u1"
    )
    assert result.ok is False
    assert result.code == "tool_unavailable"


# ---------- prompt 注入 ----------

def test_tool_context_is_injected_into_system_prompt():
    from app.services.chat_service import _build_messages

    messages = _build_messages(
        "我家宝宝身高",
        [],
        [],
        SimpleNamespace(prompt="你是育儿助手"),
        tool_context='工具：get_growth_snapshot\n数据：{"height": 70.5}',
    )

    assert "【工具结果" in messages[0].content
    assert "70.5" in messages[0].content


# ---------- 编排 ----------

def test_prepare_tool_context_hit(monkeypatch):
    from app.services import chat_service

    monkeypatch.setattr(chat_service, "MCP_TOOL_PLANNER_ENABLED", True)
    monkeypatch.setattr(chat_service.growth_store, "list_children", lambda u: [object()])
    monkeypatch.setattr(
        chat_service, "plan_tools",
        lambda q, h: ToolPlan(name="get_growth_snapshot", args={}),
    )
    monkeypatch.setattr(
        chat_service, "execute_tool",
        lambda plan, user_id: tool_executor.ToolExecution(
            ok=True, text='{"height": 70.5}'
        ),
    )

    text = chat_service._prepare_tool_context("u1", "我家宝宝最近身高", [], "general")

    assert "get_growth_snapshot" in text
    assert "70.5" in text


def test_prepare_tool_context_disabled_or_failed(monkeypatch):
    from app.services import chat_service

    monkeypatch.setattr(chat_service, "MCP_TOOL_PLANNER_ENABLED", False)
    assert chat_service._prepare_tool_context("u1", "我家宝宝身高", [], "general") == ""

    monkeypatch.setattr(chat_service, "MCP_TOOL_PLANNER_ENABLED", True)
    monkeypatch.setattr(chat_service.growth_store, "list_children", lambda u: [object()])
    monkeypatch.setattr(chat_service, "plan_tools", lambda q, h: None)
    assert chat_service._prepare_tool_context("u1", "我家宝宝身高", [], "general") == ""


def test_mcp_fc_schema_hides_user_id():
    from app.services.agent.mcp_client import MCPClient

    client = MCPClient()
    client.tools = [
        SimpleNamespace(
            name="get_growth_snapshot",
            description="growth",
            inputSchema={
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "child_id": {"type": "string"},
                },
                "required": ["user_id"],
            },
        )
    ]

    schema = client.get_tools_as_fc_format()[0]["function"]["parameters"]

    assert "user_id" not in schema["properties"]
    assert schema["required"] == []


def test_prepare_tool_context_reports_status(monkeypatch):
    """工具阶段要发进度：先告诉用户在判断，再告诉具体查什么。"""
    from app.services import chat_service

    statuses: list[str] = []
    monkeypatch.setattr(chat_service, "MCP_TOOL_PLANNER_ENABLED", True)
    monkeypatch.setattr(chat_service.growth_store, "list_children", lambda u: [object()])
    monkeypatch.setattr(
        chat_service, "plan_tools",
        lambda q, h: ToolPlan(name="get_weather", args={"city": "北京"}),
    )
    monkeypatch.setattr(
        chat_service, "execute_tool",
        lambda plan, user_id: tool_executor.ToolExecution(ok=True, text="晴，25℃"),
    )

    chat_service._prepare_tool_context(
        "u1", "北京天气怎么样，宝宝能出门吗", [], "general", on_status=statuses.append
    )

    assert statuses == ["正在判断是否需要查询数据…", "正在查询天气…"]
