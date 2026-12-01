"""讲师级汇总：按该讲师担任 lead 或 co 的课期计算，且同一评价不重复计入。"""

import uuid

from sqlalchemy import select

from app.aggregator import recompute_and_store
from app.constants import OBJECT_INSTRUCTOR
from app.models import Course, CourseSession, Review, ReviewSummary


def _row(session, scope, iid):
    return session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_INSTRUCTOR,
            ReviewSummary.object_id == iid,
        )
    )


def test_instructor_lead_and_co_union(session, scope):
    course = Course(code="C-INS", title="讲师测试课", org_id=scope.org_id, site_id=scope.site_id)
    session.add(course)
    session.flush()
    teacher = uuid.uuid4()
    # 两个课期，teacher 在 s1 是 lead、在 s2 是 co
    s1 = CourseSession(course_id=course.id, code="S1", title="课期1", lead_instructor_id=teacher,
                       co_instructor_ids=[], org_id=scope.org_id, site_id=scope.site_id)
    s2 = CourseSession(course_id=course.id, code="S2", title="课期2", lead_instructor_id=None,
                       co_instructor_ids=[str(teacher)], org_id=scope.org_id, site_id=scope.site_id)
    session.add_all([s1, s2])
    session.flush()
    session.add_all([
        Review(course_id=course.id, session_id=s1.id, member_ref="a", status="visible", overall_rating=5, content_rating=5, instructor_rating=5, organization_rating=5, tags=[], org_id=scope.org_id, site_id=scope.site_id),
        Review(course_id=course.id, session_id=s1.id, member_ref="b", status="visible", overall_rating=4, content_rating=4, instructor_rating=4, organization_rating=4, tags=[], org_id=scope.org_id, site_id=scope.site_id),
        Review(course_id=course.id, session_id=s2.id, member_ref="c", status="visible", overall_rating=3, content_rating=3, instructor_rating=3, organization_rating=3, tags=[], org_id=scope.org_id, site_id=scope.site_id),
    ])
    session.flush()
    data = recompute_and_store(session, scope, OBJECT_INSTRUCTOR, teacher)
    session.commit()
    # 两个课期三条评价都要计入，且不重复
    assert data.visible_count == 3
    assert data.distribution == {"1": 0, "2": 0, "3": 1, "4": 1, "5": 1}


def test_instructor_same_session_lead_and_co_no_duplicate(session, scope):
    course = Course(code="C-INS2", title="去重测试课", org_id=scope.org_id, site_id=scope.site_id)
    session.add(course)
    session.flush()
    teacher = uuid.uuid4()
    # 同一课期里 teacher 既是 lead 又是 co：评价只能算一次
    s = CourseSession(course_id=course.id, code="S9", title="课期9", lead_instructor_id=teacher,
                      co_instructor_ids=[str(teacher)], org_id=scope.org_id, site_id=scope.site_id)
    session.add(s)
    session.flush()
    session.add_all([
        Review(course_id=course.id, session_id=s.id, member_ref="x", status="visible", overall_rating=5, content_rating=5, instructor_rating=5, organization_rating=5, tags=[], org_id=scope.org_id, site_id=scope.site_id),
        Review(course_id=course.id, session_id=s.id, member_ref="y", status="visible", overall_rating=5, content_rating=5, instructor_rating=5, organization_rating=5, tags=[], org_id=scope.org_id, site_id=scope.site_id),
    ])
    session.flush()
    data = recompute_and_store(session, scope, OBJECT_INSTRUCTOR, teacher)
    session.commit()
    assert data.visible_count == 2  # 不是 4
    assert str(data.avg_overall) == "5.0"
