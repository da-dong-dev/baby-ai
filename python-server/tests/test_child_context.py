"""B2：宝宝档案格式化、读取与边界。"""
from datetime import date

from app.models.growth import ChildSummary, CreateChild, CreateGrowthRecord, GrowthRecord
from app.services import child_context, growth_store


def _child(**kw) -> ChildSummary:
    base = dict(
        childId="c1",
        name="小元宝",
        birthDate="2026-07-02",
        gender="male",
        recordCount=1,
        lastRecordDate="2026-11-20",
    )
    base.update(kw)
    return ChildSummary(**base)


def _record(**kw) -> GrowthRecord:
    base = dict(
        id="r1",
        date="2026-11-20",
        height=70.0,
        weight=8.5,
        headCircumference=43.0,
        sleepDuration=15.0,
        feeding=None,
        diapers=9,
        notes="不要注入的自由文本",
        createdAt="2026-11-20T00:00:00+00:00",
    )
    base.update(kw)
    return GrowthRecord(**base)


TODAY = date(2026, 12, 5)


def test_empty_children_returns_empty():
    assert child_context.format_child_context([], today=TODAY) == ""


def test_single_child_without_record():
    text = child_context.format_child_context([(_child(), None)], today=TODAY)

    assert "小元宝" in text
    assert "男" in text
    assert "5 个月 3 天" in text
    assert "最近记录：暂无" in text
    assert "不要再反问宝宝多大" in text


def test_single_child_with_record():
    text = child_context.format_child_context([(_child(), _record())], today=TODAY)

    assert "2026-11-20，15 天前" in text
    assert "身高 70cm" in text
    assert "体重 8.5kg" in text
    assert "头围 43cm" in text
    assert "睡眠 15h" in text
    assert "尿布 9 次/天" in text
    # notes 是用户自由文本，明确不注入
    assert "不要注入" not in text


def test_old_record_keeps_record_age():
    text = child_context.format_child_context(
        [(_child(), _record())], today=date(2027, 2, 20)
    )
    assert "92 天前" in text
    assert "可能已经过期" in text


def test_multiple_children_and_limit():
    kids = [
        (_child(childId="c1", name="大宝"), None),
        (_child(childId="c2", name="二宝"), None),
        (_child(childId="c3", name="三宝"), None),
    ]
    text = child_context.format_child_context(kids, today=TODAY, max_children=2)

    assert "大宝" in text and "二宝" in text
    assert "三宝" not in text
    assert "另有 1 个宝宝未列出" in text
    assert "多个宝宝" in text


def test_invalid_dates_do_not_crash():
    # 出生日期可能来自历史脏数据；记录日期用「格式合法但日历非法」的值
    text = child_context.format_child_context(
        [(_child(birthDate="not-a-date"), _record(date="2026-13-99"))],
        today=TODAY,
    )
    assert "出生日期未知" in text
    assert "2026-13-99" in text


def test_age_text_boundaries():
    assert child_context.age_text(date(2026, 12, 5), TODAY) == "0 天"
    # 1/31 出生，2/28 还没到「一个月」（按日对齐）
    assert child_context.age_text(date(2026, 1, 31), date(2026, 2, 28)) == "28 天"
    assert child_context.age_text(date(2026, 1, 31), date(2026, 3, 1)) == "1 个月 1 天"
    assert child_context.age_text(date(2026, 12, 6), TODAY).startswith("出生日期晚于今天")


def test_get_latest_record_is_user_scoped(monkeypatch, tmp_path):
    monkeypatch.setattr(growth_store, "GROWTH_DB_PATH", str(tmp_path / "growth.db"))

    alice = growth_store.create_child(
        "alice", CreateChild(name="Alice 宝宝", birthDate="2026-01-01", gender="male")
    )
    bob = growth_store.create_child(
        "bob", CreateChild(name="Bob 宝宝", birthDate="2026-01-01", gender="female")
    )
    growth_store.add_record(
        "alice", alice.childId, CreateGrowthRecord(date="2026-11-01", height=70)
    )

    assert growth_store.get_latest_record("bob", alice.childId) is None
    record = growth_store.get_latest_record("alice", alice.childId)
    assert record is not None and record.height == 70
    # Bob 自己的宝宝没有记录
    assert growth_store.get_latest_record("bob", bob.childId) is None
