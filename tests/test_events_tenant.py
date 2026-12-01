"""事件入口的租户口径：以数据库为准，事件租户只作对照，绝不因上游字段错误停更。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.constants import OBJECT_COURSE, OBJECT_SESSION
from app.events import ReviewChangedEvent, handle_review_changed
from app.models import Course, CourseSession, Review, ReviewSummary
from app.tenant import TenantScopeError


def _seed(session, scope, *, code, tag="内容实用"):
    """在指定租户下造一个课程 + 一个课期 + 两条 visible 评价。"""
    course = Course(code=code, title="事件租户课", org_id=scope.org_id, site_id=scope.site_id)
    session.add(course)
    session.flush()
    sess = CourseSession(
        course_id=course.id,
        code=code + "-S",
        title="课期",
        lead_instructor_id=uuid.uuid4(),
        co_instructor_ids=[],
        org_id=scope.org_id,
        site_id=scope.site_id,
    )
    session.add(sess)
    session.flush()
    for i, val in enumerate([5, 4]):
        session.add(
            Review(
                course_id=course.id,
                session_id=sess.id,
                member_ref=f"{code}-{i}",
                status="visible",
                overall_rating=val,
                content_rating=val,
                instructor_rating=val,
                organization_rating=val,
                tags=[tag],
                org_id=scope.org_id,
                site_id=scope.site_id,
            )
        )
    session.flush()
    return course, sess


def _all_summaries(session):
    return session.scalars(select(ReviewSummary)).all()


def test_mismatched_event_tenant_still_recomputes_with_db_scope(
    session, scope, other_scope
):
    """事件租户写错（写成 orgB 而数据在 orgA）不得拒收：用数据库 scope 完成重算并标记。"""
    course, sess = _seed(session, scope, code="EV-1")
    session.commit()

    touched = handle_review_changed(
        session,
        ReviewChangedEvent(
            course_id=course.id,
            session_id=sess.id,
            org_id=other_scope.org_id,   # 上游把租户字段写错了
            site_id=other_scope.site_id,
        ),
    )
    session.commit()

    assert touched["scope_mismatch"] is True
    assert touched["db_scope"] == f"{scope.org_id}/{scope.site_id}"
    assert touched["event_scope"] == f"{other_scope.org_id}/{other_scope.site_id}"

    # 汇总行落在数据库所属租户 orgA 下，且真的算出来了
    rows = _all_summaries(session)
    assert rows
    assert {str(r.org_id) for r in rows} == {str(scope.org_id)}
    course_row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == course.id,
        )
    )
    assert course_row is not None
    assert course_row.visible_count == 2
    assert str(course_row.avg_overall) == "4.5"
    # orgB 下没有任何行（不跨租户写入）
    assert (
        session.scalar(
            select(ReviewSummary).where(ReviewSummary.org_id == other_scope.org_id)
        )
        is None
    )


def test_course_and_session_in_different_tenants_is_rejected(session, scope, other_scope):
    """课期与课程分属不同租户属源数据损坏：拒收且不写任何汇总行。"""
    course = Course(code="EV-2-C", title="跨租户课程", org_id=other_scope.org_id,
                    site_id=other_scope.site_id)
    session.add(course)
    session.flush()
    sess = CourseSession(course_id=course.id, code="EV-2-S", title="课期",
                         lead_instructor_id=uuid.uuid4(), co_instructor_ids=[],
                         org_id=scope.org_id, site_id=scope.site_id)
    session.add(sess)
    session.flush()
    session.add(
        Review(
            course_id=course.id,
            session_id=sess.id,
            member_ref="ev2",
            status="visible",
            overall_rating=5,
            content_rating=5,
            instructor_rating=5,
            organization_rating=5,
            tags=[],
            org_id=scope.org_id,
            site_id=scope.site_id,
        )
    )
    session.flush()

    with pytest.raises(TenantScopeError):
        handle_review_changed(
            session,
            ReviewChangedEvent(
                course_id=course.id,
                session_id=sess.id,
                org_id=scope.org_id,
                site_id=scope.site_id,
            ),
        )
    session.rollback()
    assert _all_summaries(session) == []


def test_missing_session_is_rejected(session, scope):
    """事件引用的课期不存在：拒收且不写任何汇总行。"""
    with pytest.raises(TenantScopeError):
        handle_review_changed(
            session,
            ReviewChangedEvent(
                course_id=uuid.uuid4(),
                session_id=uuid.uuid4(),
                org_id=scope.org_id,
                site_id=scope.site_id,
            ),
        )
    session.rollback()
    assert _all_summaries(session) == []


def test_matched_event_tenant_reports_no_mismatch(session, scope):
    """租户一致时 scope_mismatch=False，且 touched 里仍带两条 scope 字符串。"""
    course, sess = _seed(session, scope, code="EV-3")
    session.commit()
    touched = handle_review_changed(
        session,
        ReviewChangedEvent(
            course_id=course.id,
            session_id=sess.id,
            org_id=scope.org_id,
            site_id=scope.site_id,
        ),
    )
    session.commit()
    assert touched["scope_mismatch"] is False
    assert touched["db_scope"] == touched["event_scope"]
    assert str(sess.id) in touched[OBJECT_SESSION]
