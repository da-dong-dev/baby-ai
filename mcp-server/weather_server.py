import json
import os
import sqlite3
from datetime import date
from typing import Annotated

import requests
from pydantic import Field

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("baby-tools")

# 成长库路径由 MCP client 通过环境变量传绝对路径；
# 直接手动启动 server 时退回仓库默认位置。
GROWTH_DB_PATH = os.getenv("GROWTH_DB_PATH", "../python-server/data/growth.db")


@mcp.tool()
def get_weather(
    city: Annotated[str, Field(description="城市名称，例如：北京、上海")],
    date: Annotated[str, Field(description="日期：今天/明天/后天")] = "今天",
) -> str:
    """获取指定城市指定日期的天气，每次只返回单日数据。支持今天、明天、后天"""
    # 中文日期 → 数组索引
    date_map = {"今天": 0, "明天": 1, "后天": 2}
    offset = date_map.get(date, 0)

    # 调 wttr.in 免费天气 API
    resp = requests.get(f"https://wttr.in/{city}?format=j1", timeout=10)
    resp.raise_for_status()
    forecast = resp.json()["weather"][offset]

    result = {
        "city": city,
        "date": forecast["date"],
        "max_temp": forecast["maxtempC"],
        "min_temp": forecast["mintempC"],
        "weather_desc": forecast["hourly"][0]["weatherDesc"][0]["value"],
    }
    return json.dumps(result, ensure_ascii=False)




def _connect_growth() -> sqlite3.Connection:
    conn = sqlite3.connect(GROWTH_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _months_between(birth: str, at: str) -> tuple[float, int]:
    """按记录日期算月龄（近似：天数 / 30.44）和天数。"""
    b = date.fromisoformat(birth)
    a = date.fromisoformat(at)
    days = (a - b).days
    return round(days / 30.44, 1), days


@mcp.tool()
def get_growth_snapshot(
    user_id: Annotated[str, Field(description="内部身份参数，由服务端注入，模型不可见")],
    child_id: Annotated[str | None, Field(description="可选；不传则返回该用户全部宝宝")] = None,
) -> str:
    """查询当前用户宝宝档案和最近一次成长记录（只读）。"""
    conn = _connect_growth()
    try:
        sql = """
            SELECT child_id, name, birth_date, gender
            FROM children
            WHERE user_id = ?
        """
        args: list = [user_id]
        if child_id:
            sql += " AND child_id = ?"
            args.append(child_id)
        children = conn.execute(sql + " ORDER BY created_at", args).fetchall()

        result = []
        for child in children:
            record = conn.execute(
                """
                SELECT date, height, weight, head_circumference, sleep_duration,
                       feeding, diapers, notes
                FROM records
                WHERE child_id = ?
                ORDER BY date DESC, created_at DESC
                LIMIT 1
                """,
                (child["child_id"],),
            ).fetchone()

            latest = None
            if record is not None:
                age_months, age_days = _months_between(child["birth_date"], record["date"])
                latest = {
                    "date": record["date"],
                    "height": record["height"],
                    "weight": record["weight"],
                    "head_circumference": record["head_circumference"],
                    "sleep_duration": record["sleep_duration"],
                    "diapers": record["diapers"],
                    "age_months": age_months,
                    "age_days": age_days,
                }

            result.append(
                {
                    "child_id": child["child_id"],
                    "name": child["name"],
                    "birth_date": child["birth_date"],
                    "gender": child["gender"],
                    "latest_record": latest,
                }
            )
    finally:
        conn.close()

    return json.dumps(
        {
            "children": result,
            "note": "数据来自用户录入，可能不是最新；回答时请带上记录日期。",
        },
        ensure_ascii=False,
    )


if __name__ == "__main__":
    mcp.run()
