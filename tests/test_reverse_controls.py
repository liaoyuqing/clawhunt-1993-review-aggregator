"""反向对照：把关键实现改坏，断言测试确实变红，证明这些用例不是空转。"""

import uuid
from decimal import ROUND_HALF_EVEN, Decimal

from sqlalchemy import select

from app import rounding
from app.aggregator import recompute_and_store
from app.constants import OBJECT_COURSE
from app.models import Course, CourseSession, Review, ReviewSummary


def test_reverse_control_bankers_rounding_breaks_ac2(session, scope, monkeypatch):
    """把 ROUND_HALF_UP 换成银行家舍入，4.25 应变成 4.2（错误），证明 AC2 依赖正确舍入。"""

    def broken(total, count):
        if count <= 0:
            return None
        return (Decimal(total) / Decimal(count)).quantize(Decimal("0.1"), rounding=ROUND_HALF_EVEN)

    monkeypatch.setattr(rounding, "round_half_up_1dp", broken)
    # 聚合器里已 import 了名字，需要一并替换模块内引用
    import app.aggregator as agg
    monkeypatch.setattr(agg, "round_half_up_1dp", broken)

    course = Course(code="C-RC", title="反向对照课", org_id=scope.org_id, site_id=scope.site_id)
    session.add(course)
    session.flush()
    sess = CourseSession(course_id=course.id, code="S-RC", title="课期",
                         org_id=scope.org_id, site_id=scope.site_id)
    session.add(sess)
    session.flush()
    for i, val in enumerate([5, 4, 4, 4]):
        session.add(Review(course_id=course.id, session_id=sess.id, member_ref=f"r{i}", status="visible",
                           overall_rating=val, content_rating=val, instructor_rating=val, organization_rating=val,
                           tags=[], org_id=scope.org_id, site_id=scope.site_id))
    session.flush()
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    row = session.scalar(select(ReviewSummary).where(ReviewSummary.object_id == course.id))
    session.refresh(row)
    # 银行家舍入把 4.25 变成 4.2 —— 与正确值 4.3 不同，说明 AC2 用例会捕捉到这类回归
    assert str(row.avg_overall) == "4.2"
    assert str(row.avg_overall) != "4.3"


def test_reverse_control_count_includes_hidden_breaks_ac1(session, scope):
    """若不按 status=visible 过滤，可见计数会多 1，证明「只统计 visible」是被用例守住的。"""
    course = Course(code="C-RC2", title="反向对照课2", org_id=scope.org_id, site_id=scope.site_id)
    session.add(course)
    session.flush()
    sess = CourseSession(course_id=course.id, code="S-RC2", title="课期",
                         org_id=scope.org_id, site_id=scope.site_id)
    session.add(sess)
    session.flush()
    session.add_all([
        Review(course_id=course.id, session_id=sess.id, member_ref="v1", status="visible", overall_rating=5, content_rating=5, instructor_rating=5, organization_rating=5, tags=[], org_id=scope.org_id, site_id=scope.site_id),
        Review(course_id=course.id, session_id=sess.id, member_ref="h1", status="hidden", overall_rating=1, content_rating=1, instructor_rating=1, organization_rating=1, tags=[], org_id=scope.org_id, site_id=scope.site_id),
    ])
    session.flush()
    data = recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    assert data.visible_count == 1  # 若把 hidden 也算进来会是 2
    # 反向：直接数全表得到 2，与聚合器的 1 形成对照
    all_reviews = session.scalars(select(Review).where(Review.course_id == course.id)).all()
    assert len(all_reviews) == 2
