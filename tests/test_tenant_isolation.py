"""租户隔离：全量校正、可见性归集、UPSERT 落库都不得跨租户。"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select

from app.aggregator import recompute_and_store
from app.constants import OBJECT_COURSE, OBJECT_INSTRUCTOR
from app.jobs.daily_recalc import list_tenants
from app.models import Course, CourseSession, Review, ReviewSummary
from app.recalc import run_full_recalc
from app.tenant import TenantScope


def _seed(session, scope, *, code, instructor, overalls, tag="内容实用"):
    """在指定租户下造一个课程 + 一个课期 + 若干 visible 评价。"""
    course = Course(code=code, title="租户隔离课", org_id=scope.org_id, site_id=scope.site_id)
    session.add(course)
    session.flush()
    sess = CourseSession(
        course_id=course.id,
        code=code + "-S",
        title="课期",
        lead_instructor_id=instructor,
        co_instructor_ids=[],
        org_id=scope.org_id,
        site_id=scope.site_id,
    )
    session.add(sess)
    session.flush()
    for i, val in enumerate(overalls):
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


def _summary_state(session, scope):
    rows = session.scalars(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id, ReviewSummary.site_id == scope.site_id
        )
    ).all()
    return {
        (r.object_type, str(r.object_id)): (
            r.visible_count,
            str(r.avg_overall),
            r.distribution,
            tuple(r.top_tags),
        )
        for r in rows
    }


def test_full_recalc_does_not_touch_other_tenant(session, scope, other_scope):
    # A 租户：三条 5 星；B 租户：两条 1 星
    a_course, a_sess = _seed(session, scope, code="A-1", instructor=uuid.uuid4(), overalls=[5, 5, 5])
    b_course, b_sess = _seed(
        session, other_scope, code="B-1", instructor=uuid.uuid4(), overalls=[1, 1], tag="组织有序"
    )
    session.commit()
    # 两个租户都先增量一次，B 的汇总行先落地
    recompute_and_store(session, scope, OBJECT_COURSE, a_course.id)
    recompute_and_store(session, other_scope, OBJECT_COURSE, b_course.id)
    session.commit()
    before = _summary_state(session, other_scope)
    assert before  # B 租户确实有汇总行

    report = run_full_recalc(session, scope)  # 只校正 A 租户
    session.commit()

    after = _summary_state(session, other_scope)
    # B 租户的汇总行数量不变、值也不变（既没被重算，也没被清零）
    assert after == before
    assert before[(OBJECT_COURSE, str(b_course.id))] == (2, "1.0", {"1": 2, "2": 0, "3": 0, "4": 0, "5": 0}, ("组织有序",))
    # A 租户的行确实被校正过，且租户字段写的是 A
    a_row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == a_course.id,
        )
    )
    assert a_row.visible_count == 3
    assert str(a_row.avg_overall) == "5.0"
    assert report.checked >= 2  # course + session（讲师键也在内）


def test_instructor_same_id_across_tenants_not_polluted(session, scope, other_scope):
    # 同一个讲师 UUID 在两个租户下都当 lead：均分只能来自各自租户
    shared_instructor = uuid.uuid4()
    a_course, _ = _seed(session, scope, code="A-2", instructor=shared_instructor, overalls=[5, 5])
    _seed(session, other_scope, code="B-2", instructor=shared_instructor, overalls=[1, 1, 1])
    session.commit()

    data_a = recompute_and_store(session, scope, OBJECT_INSTRUCTOR, shared_instructor)
    data_b = recompute_and_store(session, other_scope, OBJECT_INSTRUCTOR, shared_instructor)
    session.commit()
    # A 租户均分不含 B 租户那三条 1 星
    assert data_a.visible_count == 2
    assert str(data_a.avg_overall) == "5.0"
    assert data_b.visible_count == 3
    assert str(data_b.avg_overall) == "1.0"
    # 同一个 object_id 在两个租户下各有一行汇总，互不覆盖
    rows = session.scalars(
        select(ReviewSummary).where(
            ReviewSummary.object_type == OBJECT_INSTRUCTOR,
            ReviewSummary.object_id == shared_instructor,
        )
    ).all()
    assert len(rows) == 2
    assert {str(r.org_id) for r in rows} == {str(scope.org_id), str(other_scope.org_id)}
    assert rows[0].id != rows[1].id


def test_upsert_writes_explicit_tenant_not_db_default(session, other_scope):
    # 不显式写租户时数据库会用 gen_random_uuid() 生成不同值；这里断言落库的就是 scope
    course, _ = _seed(session, other_scope, code="B-3", instructor=uuid.uuid4(), overalls=[4])
    recompute_and_store(session, other_scope, OBJECT_COURSE, course.id)
    session.commit()
    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == other_scope.org_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == course.id,
        )
    )
    assert row is not None
    # 汇总行的租户 == 源课程行的租户（不是数据库随机默认值）
    assert (row.org_id, row.site_id) == other_scope.as_tuple()
    assert (row.org_id, row.site_id) == (course.org_id, course.site_id)


def test_daily_job_enumerates_all_tenants(session, scope, other_scope):
    _seed(session, scope, code="A-4", instructor=uuid.uuid4(), overalls=[5])
    _seed(session, other_scope, code="B-4", instructor=uuid.uuid4(), overalls=[2])
    session.commit()
    tenants = list_tenants(session)
    pairs = {t.as_tuple() for t in tenants}
    assert scope.as_tuple() in pairs
    assert other_scope.as_tuple() in pairs
    assert len(tenants) == len(pairs)  # 去重


def test_daily_job_covers_tenant_with_only_leftover_summary(session):
    """源数据已删、只剩汇总行的租户也要被枚举到，并在全量校正里被清零。

    这是 defect 的回归用例：只从 acad_course / acad_session 枚举租户时，这种租户
    永远不会被访问，残留汇总行永远不会被校正。
    """
    orphan = TenantScope(
        org_id=uuid.UUID("55555555-5555-4555-8555-555555555555"),
        site_id=uuid.UUID("66666666-6666-4666-8666-666666666666"),
    )
    stale_object = uuid.uuid4()
    session.add(
        ReviewSummary(
            object_type=OBJECT_COURSE,
            object_id=stale_object,
            visible_count=7,
            avg_overall=Decimal("5.0"),
            avg_content=Decimal("5.0"),
            avg_instructor=Decimal("5.0"),
            avg_organization=Decimal("5.0"),
            distribution={"1": 0, "2": 0, "3": 0, "4": 0, "5": 7},
            top_tags=["内容实用"],
            org_id=orphan.org_id,
            site_id=orphan.site_id,
        )
    )
    session.commit()
    # 该租户没有任何 course / session 行，只有这一条汇总
    assert session.scalar(select(Course).where(Course.org_id == orphan.org_id)) is None
    assert session.scalar(select(CourseSession).where(CourseSession.org_id == orphan.org_id)) is None

    tenants = list_tenants(session)
    assert orphan.as_tuple() in {t.as_tuple() for t in tenants}

    report = run_full_recalc(session, orphan)
    session.commit()
    assert report.checked >= 1
    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == orphan.org_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == stale_object,
        )
    )
    assert row is not None  # 不是删行，是按全量结果覆盖成空值
    assert row.visible_count == 0
    assert row.avg_overall is None
    assert report.drifted_rows == 1
