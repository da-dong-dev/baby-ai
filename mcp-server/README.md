# MCP Server — 育儿工具服务（天气 + 成长快照）

## 虚拟环境

> 需要 Python >= 3.10

```bash
# 创建（仅第一次，用 python3.12 指定版本）
python3.12 -m venv venv

# 激活
source venv/bin/activate

# 安装依赖
uv pip install -r requirements.txt
```

## 启动

```bash
cd mcp-server
source venv/bin/activate
python weather_server.py          # 直接测试 MCP 协议
```

## 工具

| 工具 | 说明 | 身份 |
|---|---|---|
| `get_weather` | 城市天气（今天/明天/后天） | 无 |
| `get_growth_snapshot` | 宝宝档案 + 最近一次成长记录 | `user_id` 由服务端注入，不下发给模型 |

`get_growth_snapshot` 读取成长库，路径由环境变量传入：

```bash
GROWTH_DB_PATH=/absolute/path/to/growth.db python weather_server.py
```

## MCP 协议

| 方法 | 说明 |
|------|------|
| `tools/list` | 返回可用工具列表 |
| `tools/call` | 执行指定工具 |
