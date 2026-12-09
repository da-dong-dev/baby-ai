from contextvars import ContextVar
from datetime import date

from app.utils.logger import logger

# 请求级用量收集器：评测接口要的是「这一轮烧了多少」，不是全进程日账单。
# 用可变 dict 而不是每次 set 新值，子任务/线程拿到的是同一个引用。
_usage_local: ContextVar[dict | None] = ContextVar("request_usage", default=None)


class CostTracker:
    """
    Token 用量与成本追踪器

    功能：
    1. 记录每次 LLM 调用的 Token 消耗
    2. 提供当日成本估算
    3. 支持每日成本上限判断（公开演示的熔断依据）

    注意：计数在进程内存里，进程重启会归零；跨天会自动重置。
    对 demo 够用；生产应落 Redis/DB 并跨实例共享。
    """

    def __init__(self):
        self._day = date.today()
        self.daily_prompt_tokens = 0
        self.daily_completion_tokens = 0

    def _reset_if_new_day(self) -> None:
        today = date.today()
        if today != self._day:
            self._day = today
            self.daily_prompt_tokens = 0
            self.daily_completion_tokens = 0

    # ---- Token 记录 ----
    def begin_request(self) -> dict:
        """开始收集一次请求的用量；返回的 dict 由调用方在结束时取走。"""
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        _usage_local.set(usage)
        return usage

    def end_request(self) -> dict | None:
        """结束请求级收集；没有开始过返回 None。"""
        usage = _usage_local.get()
        _usage_local.set(None)
        return usage

    def record(self, prompt_tokens: int, completion_tokens: int):
        """记录一次 LLM 调用的 Token 消耗（同时累加日账单与当前请求）。"""
        self._reset_if_new_day()
        self.daily_prompt_tokens += prompt_tokens
        self.daily_completion_tokens += completion_tokens
        usage = _usage_local.get()
        if usage is not None:
            usage["prompt_tokens"] += prompt_tokens
            usage["completion_tokens"] += completion_tokens
        logger.info(
            "消耗用量 | prompt_tokens=%s, completion_tokens=%s",
            prompt_tokens,
            completion_tokens,
        )

    # ---- 成本估算 ----

    def get_daily_cost(self) -> dict:
        """
        返回当日费用估算（单位：元）
        DeepSeek 参考价格：
        - 输入：¥1 / 百万 Token
        - 输出：¥2 / 百万 Token
        """
        self._reset_if_new_day()

        input_cost = self.daily_prompt_tokens / 1_000_000 * 1.0
        output_cost = self.daily_completion_tokens / 1_000_000 * 2.0

        return {
            "date": self._day.isoformat(),
            "prompt_tokens": self.daily_prompt_tokens,
            "completion_tokens": self.daily_completion_tokens,
            "total_tokens": self.daily_prompt_tokens + self.daily_completion_tokens,
            "estimated_cost_yuan": round(input_cost + output_cost, 6),
        }

    def over_budget(self, limit_yuan: float) -> bool:
        """当日估算成本是否已达到上限。limit_yuan <= 0 表示不限制。"""
        if limit_yuan <= 0:
            return False
        return self.get_daily_cost()["estimated_cost_yuan"] >= limit_yuan


# 全局单例，所有 LLM 调用共享
cost_tracker = CostTracker()
