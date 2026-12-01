"""AC1：隐藏一条 5 星评价后，课程均分按剩余 visible 评价重算。"""

from sqlalchemy import select

from app.aggregator import recompute_and_store
from app.constants import OBJECT_COURSE
from app.models import ReviewSummary


def _summary_row(session, scope, object_id):
    return session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == object_id,
        )
    )


def test_hide_one_star_recomputes(session, scope, seeded):
    course = seeded["course"]
    # 初始三条 visible（5,4,5）整体均分 = 14/3 = 4.666... -> 4.7
    data = recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    assert data.visible_count == 3
    assert str(data.avg_overall) == "4.7"

    # 隐藏那条 5 星评价
    five_star = seeded["reviews"][0]
    assert five_star.overall_rating == 5
    five_star.status = "hidden"
    session.flush()

    data2 = recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    row = _summary_row(session, scope, course.id)
    # 剩余可见 (4,5) 整体均分 = 9/2 = 4.5
    assert data2.visible_count == 2
    assert str(row.avg_overall) == "4.5"
    assert row.visible_count == 2
    assert row.distribution == {"1": 0, "2": 0, "3": 0, "4": 1, "5": 1}


def test_hidden_never_counted(session, scope, seeded):
    course = seeded["course"]
    data = recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    # seeded 里那条 hidden 的 1 星从没算进去：visible_count 只有 3
    assert data.visible_count == 3
    assert data.distribution["1"] == 0
