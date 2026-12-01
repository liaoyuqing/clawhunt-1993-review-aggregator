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
