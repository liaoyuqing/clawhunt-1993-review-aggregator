"""AC3：人为改错增量结果 -> 每日全量校正恢复正确值并写差异日志。"""

from sqlalchemy import select

from app.aggregator import recompute_and_store
from app.constants import OBJECT_COURSE
from app.models import RecalcDiff, ReviewSummary
from app.recalc import run_full_recalc


def test_daily_full_recalc_fixes_drift(session, scope, seeded):
    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()

    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == course.id,
        )
    )
    correct = str(row.avg_overall)
    # 人为把增量结果改错：把均分改成明显错误的值
    row.avg_overall = __import__("decimal").Decimal("1.0")
    row.visible_count = 99
    session.commit()

    report = run_full_recalc(session, scope)
    session.commit()

    fixed = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == course.id,
        )
    )
    session.refresh(fixed)
    assert str(fixed.avg_overall) == correct
    assert fixed.visible_count == 3

    diffs = session.scalars(
        select(RecalcDiff).where(
            RecalcDiff.run_id == report.run_id,
            RecalcDiff.object_type == OBJECT_COURSE,
            RecalcDiff.object_id == course.id,
        )
    ).all()
    fields = {d.field_name: (d.old_value, d.new_value) for d in diffs}
    assert "avg_overall" in fields
    assert fields["avg_overall"][1] == correct
    assert fields["visible_count"] == ("99", "3")
    assert report.drifted_rows >= 1


def test_no_drift_no_diff_rows(session, scope, seeded):
    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    report = run_full_recalc(session, scope)
    session.commit()
    diffs = session.scalars(
        select(RecalcDiff).where(RecalcDiff.run_id == report.run_id)
    ).all()
    # 增量已经算对，全量校正不应产生任何差异
    assert len(diffs) == 0


def test_soft_deleted_review_is_excluded_and_recalc_zeroes_it(session, scope, seeded):
    """软删的评价不再计入：增量重算当场生效，全量校正把残留汇总一并清零。"""
    from datetime import datetime, timezone

    from app.models import Review

    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()

    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_COURSE,
            ReviewSummary.object_id == course.id,
        )
    )
    before = row.visible_count

    # 软删一条 visible 评价（deleted_at 非空），不物理删除
    review = session.scalars(
        select(Review).where(Review.member_ref == "m1", Review.org_id == scope.org_id)
    ).one()
    review.deleted_at = datetime.now(timezone.utc)
    session.commit()

    report = run_full_recalc(session, scope)
    session.commit()
    session.refresh(row)
    assert row.visible_count == before - 1
    assert report.checked >= 1


def test_full_recalc_clears_instructor_summary_left_after_sessions_gone(session, scope, seeded):
    """讲师不再带任何课期时，残留的讲师级汇总必须被清零（全量与增量一致）。"""
    from datetime import datetime, timezone

    from app.constants import OBJECT_INSTRUCTOR
    from app.models import CourseSession

    lead = seeded["lead"]
    recompute_and_store(session, scope, OBJECT_INSTRUCTOR, lead)
    session.commit()
    row = session.scalar(
        select(ReviewSummary).where(
            ReviewSummary.org_id == scope.org_id,
            ReviewSummary.site_id == scope.site_id,
            ReviewSummary.object_type == OBJECT_INSTRUCTOR,
            ReviewSummary.object_id == lead,
        )
    )
    assert row.visible_count > 0

    # 两个课期都软删：讲师的来源消失，只剩汇总行
    for sess in session.scalars(select(CourseSession).where(CourseSession.org_id == scope.org_id)):
        sess.deleted_at = datetime.now(timezone.utc)
    session.commit()

    report = run_full_recalc(session, scope)
    session.commit()
    session.refresh(row)
    assert row.visible_count == 0
    assert row.avg_overall is None
    assert report.drifted_rows >= 1
