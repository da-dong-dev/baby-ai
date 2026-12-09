"""请求级 token 收集：不能把并发/相邻请求的用量串在一起。"""
from app.core.cost_tracker import cost_tracker


def test_begin_end_request_scopes_usage():
    first = cost_tracker.begin_request()
    cost_tracker.record(100, 20)
    cost_tracker.record(50, 5)
    assert cost_tracker.end_request() is first
    assert first == {"prompt_tokens": 150, "completion_tokens": 25}

    second = cost_tracker.begin_request()
    cost_tracker.record(7, 3)
    assert cost_tracker.end_request() == {"prompt_tokens": 7, "completion_tokens": 3}


def test_record_without_request_still_updates_daily():
    assert cost_tracker.end_request() is None
    before = cost_tracker.get_daily_cost()
    cost_tracker.record(10, 2)
    after = cost_tracker.get_daily_cost()
    assert after["prompt_tokens"] == before["prompt_tokens"] + 10
    assert after["completion_tokens"] == before["completion_tokens"] + 2
