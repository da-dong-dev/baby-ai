"""工具决策前的粗筛（gate）。

只决定「值不值得多花一次 planner LLM 调用」，**不选工具**。
倾向宽而不是窄：漏掉正常问法，用户就永远用不上工具；多放一个无关问题进来，
最多多一次 planner 调用。

不进入 planner 的两类：

- `off_topic`：与育儿无关；
- `emergency`：急救要快，不额外加延迟。
"""
from typing import Literal

Intent = str

GROWTH_WORDS = (
    "身高", "体重", "头围", "囟门", "多高", "多重", "多胖", "偏矮", "偏瘦",
    "长高", "长肉", "发育", "生长", "体检", "儿保", "记录", "档案", "数据",
)
BABY_WORDS = ("宝宝", "孩子", "娃", "儿子", "女儿", "我家")
DATA_WORDS = (
    "多少", "多高", "多重", "怎么样", "正常吗", "达标吗", "查一下", "看一下",
    "有记录", "记录", "档案", "数据",
)
WEATHER_WORDS = ("天气", "下雨", "下雪", "降温", "升温", "冷", "热", "穿", "出门", "雾霾", "风")
CITY_WORDS = (
    "北京", "上海", "广州", "深圳", "杭州", "成都", "重庆", "武汉", "西安",
    "南京", "天津", "苏州", "郑州", "长沙", "青岛", "大连", "厦门", "福州",
    "济南", "合肥", "昆明", "宁波", "无锡", "石家庄", "太原", "沈阳", "长春",
    "哈尔滨", "南昌", "贵阳", "南宁", "海口", "兰州", "银川", "乌鲁木齐",
    "呼和浩特", "拉萨", "西宁",
)

GateReason = Literal[
    "empty",
    "off_topic",
    "emergency",
    "weather",
    "growth",
    "baby_data",
    "intent_baby",
    "low_signal",
]


def _contains(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


def should_plan_tools(question: str, intent: Intent, has_children: bool) -> tuple[bool, GateReason]:
    """是否进入工具决策；返回 (是否, 原因)。原因写进 trace。"""
    text = (question or "").strip()
    if not text:
        return False, "empty"
    if intent == "off_topic":
        return False, "off_topic"
    if intent == "emergency":
        return False, "emergency"

    # 天气不需要宝宝档案，但需要城市；没有城市时 planner 也无法填参数
    if _contains(text, WEATHER_WORDS) and _contains(text, CITY_WORDS):
        return True, "weather"

    if has_children and _contains(text, GROWTH_WORDS):
        return True, "growth"

    if has_children and _contains(text, BABY_WORDS) and _contains(text, DATA_WORDS):
        return True, "baby_data"

    # 兜底：日常护理/一般问题 + 宝宝指代，宁可多问模型一次
    if has_children and intent in ("daily_care", "general") and _contains(text, BABY_WORDS):
        return True, "intent_baby"

    return False, "low_signal"
