"""AC2：真库写入后读回，验证 4.25->4.3、4.24->4.2 落库为 1 位小数。"""

import uuid

from sqlalchemy import select

from app.aggregator import recompute_and_store
from app.constants import OBJECT_COURSE
from app.models import Course, CourseSession, Review, ReviewSummary


def _seed(session, overalls):
    """按给定整数评分序列造一个课程+课期+若干 visible 评价。"""
    course = Course(code="C-R-" + uuid.uuid4().hex[:8], title="舍入测试课")
    session.add(course)
    session.flush()
    sess = CourseSession(course_id=course.id, code="S-R-" + uuid.uuid4().hex[:8], title="舍入课期")
    session.add(sess)
    session.flush()
    for i, val in enumerate(overalls):
        session.add(Review(
            course_id=course.id, session_id=sess.id, member_ref=f"r{i}", status="visible",
            overall_rating=val, content_rating=val, instructor_rating=val, organization_rating=val, tags=[],
        ))
    session.flush()
    return course


def _read(session, course_id):
    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == course_id,
        )
    )
    session.refresh(row)
    return row


def test_4_25_stored_as_4_3(session):
    # (5+4+4+4)/4 = 17/4 = 4.25；ROUND_HALF_UP 应为 4.3（银行家舍入会得到 4.2）
    c = _seed(session, [5, 4, 4, 4])
    recompute_and_store(session, OBJECT_COURSE, c.id)
    session.commit()
    assert str(_read(session, c.id).avg_overall) == "4.3"


def test_4_24_stored_as_4_2(session):
    # 19 个 4 分 + 6 个 5 分 = 106/25 = 4.24 -> 4.2
    overalls = [4] * 19 + [5] * 6
    assert sum(overalls) / len(overalls) == 4.24
    c = _seed(session, overalls)
    recompute_and_store(session, OBJECT_COURSE, c.id)
    session.commit()
    assert str(_read(session, c.id).avg_overall) == "4.2"
