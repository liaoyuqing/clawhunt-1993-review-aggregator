"""AC2：真库写入后读回，验证 4.25->4.3、4.24->4.2 落库为 1 位小数。"""

import uuid

from sqlalchemy import select

from app.aggregator import recompute_and_store
from app.constants import OBJECT_COURSE
from app.models import Course, CourseSession, Review, ReviewSummary


def _seed(session, scope, overalls):
    """按给定整数评分序列造一个课程+课期+若干 visible 评价。"""
    course = Course(code="C-R-" + uuid.uuid4().hex[:8], title="舍入测试课",
                    org_id=scope.org_id, site_id=scope.site_id)
    session.add(course)
    session.flush()
    sess = CourseSession(course_id=course.id, code="S-R-" + uuid.uuid4().hex[:8], title="舍入课期",
                         org_id=scope.org_id, site_id=scope.site_id)
    session.add(sess)
    session.flush()
    for i, val in enumerate(overalls):
        session.add(Review(
            course_id=course.id, session_id=sess.id, member_ref=f"r{i}", status="visible",
            overall_rating=val, content_rating=val, instructor_rating=val, organization_rating=val, tags=[],
            org_id=scope.org_id, site_id=scope.site_id,
        ))
    session.flush()
    return course


def _read(session, scope, course_id):
    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == course_id,
        )
    )
    session.refresh(row)
    return row


def test_4_25_stored_as_4_3(session, scope):
    # (5+4+4+4)/4 = 17/4 = 4.25；ROUND_HALF_UP 应为 4.3（银行家舍入会得到 4.2）
    c = _seed(session, scope, [5, 4, 4, 4])
    recompute_and_store(session, scope, OBJECT_COURSE, c.id)
    session.commit()
    assert str(_read(session, scope, c.id).avg_overall) == "4.3"


def test_4_24_stored_as_4_2(session, scope):
    # 19 个 4 分 + 6 个 5 分 = 106/25 = 4.24 -> 4.2
    overalls = [4] * 19 + [5] * 6
    assert sum(overalls) / len(overalls) == 4.24
    c = _seed(session, scope, overalls)
    recompute_and_store(session, scope, OBJECT_COURSE, c.id)
    session.commit()
    assert str(_read(session, scope, c.id).avg_overall) == "4.2"


def test_rating_check_constraint_rejects_out_of_range(session, scope):
    """1–5 由库层 CHECK 兜住：越界评分插不进去，故 distribution 只会出现 1–5 的键。"""
    import pytest
    from sqlalchemy.exc import IntegrityError

    c = _seed(session, scope, [5])
    session.commit()
    bad = Review(
        course_id=c.id,
        session_id=session.scalars(select(CourseSession.id).where(CourseSession.course_id == c.id)).first(),
        member_ref="bad-6",
        status="visible",
        overall_rating=6,
        content_rating=3,
        instructor_rating=3,
        organization_rating=3,
        org_id=scope.org_id,
        site_id=scope.site_id,
    )
    session.add(bad)
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
