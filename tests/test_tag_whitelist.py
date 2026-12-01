"""top_tags 白名单：自由文本（含 HTML 脚本串）不得进入汇总字段。"""

from types import SimpleNamespace

from app.aggregator import summarize


def _r(overall, tags=None):
    return SimpleNamespace(
        overall_rating=overall,
        content_rating=overall,
        instructor_rating=overall,
        organization_rating=overall,
        tags=tags or [],
    )


def test_top_tags_rejects_free_form_and_script_tags():
    # 前端/客户端提交的自由文本（含 <script>）不在 PRESET_TAGS 白名单内，必须被丢弃且不进库
    payload = "<script>alert(1)</script>"
    rows = [
        _r(5, tags=[payload, "内容实用"]),
        _r(5, tags=[payload, "内容实用"]),
        _r(4, tags=["onerror=alert(1)", "讲师专业"]),
    ]
    data = summarize(rows)
    assert data.visible_count == 3
    assert payload not in data.top_tags
    assert "onerror=alert(1)" not in data.top_tags
    assert all(t in ("内容实用", "讲师专业", "组织有序", "互动充分", "案例丰富", "节奏适中", "资料完整", "场地舒适") for t in data.top_tags)
    assert data.top_tags == ["内容实用", "讲师专业"]
