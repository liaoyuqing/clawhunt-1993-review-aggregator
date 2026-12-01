"""聚合器纯计算：只统计 visible、分布、top_tags 排序。"""

from types import SimpleNamespace

from app.aggregator import summarize


def _r(overall, content=None, instructor=None, organization=None, tags=None):
    return SimpleNamespace(
        overall_rating=overall,
        content_rating=content if content is not None else overall,
        instructor_rating=instructor if instructor is not None else overall,
        organization_rating=organization if organization is not None else overall,
        tags=tags or [],
    )


def test_summarize_distribution_and_avgs():
    rows = [_r(5), _r(4), _r(4), _r(3)]
    data = summarize(rows)
    assert data.visible_count == 4
    assert data.avg_overall == 4.0  # (5+4+4+3)/4 = 4.0
    assert data.distribution == {"1": 0, "2": 0, "3": 1, "4": 2, "5": 1}


def test_top_tags_only_preset_and_ranked():
    rows = [_r(5, tags=["内容实用", "讲师专业"]), _r(5, tags=["内容实用"]), _r(5, tags=["外星短语", "讲师专业"])]
    data = summarize(rows)
    # 内容实用 2 次排第一；讲师专业 2 次但下标更靠后；外星短语不属预设，忽略
    assert data.top_tags[0] == "内容实用"
    assert "外星短语" not in data.top_tags
    assert data.top_tags == ["内容实用", "讲师专业"]


def test_empty_returns_none_avgs():
    data = summarize([])
    assert data.visible_count == 0
    assert data.avg_overall is None
    assert data.top_tags == []
