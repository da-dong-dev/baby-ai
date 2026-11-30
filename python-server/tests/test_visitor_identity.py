"""访客身份：默认 Alice 按浏览器分桶，Bob 仍是共享演示账号。"""
from fastapi import Header

from app.core.auth import visitor_user_id


def test_same_visitor_stable() -> None:
    assert visitor_user_id("browser-a-123456") == visitor_user_id("browser-a-123456")


def test_different_visitors_isolated() -> None:
    assert visitor_user_id("browser-a-123456") != visitor_user_id("browser-b-123456")


def test_invalid_visitor_returns_none() -> None:
    assert visitor_user_id("bad value") is None
    assert visitor_user_id(Header(None)) is None  # 直接调用时默认值是 Header 对象
