"""端到端演示：在 Alembic 建好的真 PG16 库上依次复现 AC1/AC2/AC3，并把机器可读证据写到 docs/checks/。"""

from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, text

from app.aggregator import recompute_and_store
from app.constants import OBJECT_COURSE
from app.db import get_session_factory
from app.jobs.daily_recalc import run_daily_recalc
from app.models import Course, CourseSession, Review, ReviewSummary

CHECKS = Path(os.environ.get("ACAD_DIFF_LOG_DIR", "docs/checks"))


def _truncate(session) -> None:
    for tbl in ("acad_review_recalc_diff", "acad_review_summary", "acad_review", "acad_session", "acad_course"):
        session.execute(text(f"TRUNCATE TABLE {tbl} RESTART IDENTITY CASCADE"))


def _seed(session, overalls):
    course = Course(code="DEMO-" + uuid.uuid4().hex[:6], title="演示课程")
    session.add(course)
    session.flush()
    sess = CourseSession(course_id=course.id, code="DEMO-S-" + uuid.uuid4().hex[:6], title="演示课期")
    session.add(sess)
    session.flush()
    for i, val in enumerate(overalls):
        session.add(Review(course_id=course.id, session_id=sess.id, member_ref=f"m{i}", status="visible",
                           overall_rating=val, content_rating=val, instructor_rating=val,
                           organization_rating=val, tags=[]))
    session.flush()
    return course, sess


def main() -> None:
    CHECKS.mkdir(parents=True, exist_ok=True)
    factory = get_session_factory()
    db = factory()
    evidence = []

    # ---- AC1：隐藏一条 5 星评价，课程均分重算 ----
    _truncate(db)
    course, sess = _seed(db, [5, 4, 5])
    first = recompute_and_store(db, OBJECT_COURSE, course.id)
    db.commit()
    before = str(first.avg_overall)
    five_star = db.scalar(select(Review).where(Review.course_id == course.id, Review.overall_rating == 5))
    five_star.status = "hidden"
    db.flush()
    after_data = recompute_and_store(db, OBJECT_COURSE, course.id)
    db.commit()
    after = str(after_data.avg_overall)
    evidence.append({"ac": "AC1", "item": "hide_one_5star_course_avg", "before": before, "after_hide": after,
                     "visible_before": 3, "visible_after": after_data.visible_count, "evidence": "docs/checks/ac-evidence.json"})

    # ---- AC2：4.25 -> 4.3、4.24 -> 4.2 ----
    _truncate(db)
    c425, _ = _seed(db, [5, 4, 4, 4])          # 17/4 = 4.25
    d425 = recompute_and_store(db, OBJECT_COURSE, c425.id)
    db.commit()
    c424, _ = _seed(db, [4] * 19 + [5] * 6)     # 106/25 = 4.24
    d424 = recompute_and_store(db, OBJECT_COURSE, c424.id)
    db.commit()
    evidence.append({"ac": "AC2", "item": "round_half_up", "raw_425": "4.25", "stored_425": str(d425.avg_overall),
                     "raw_424": "4.24", "stored_424": str(d424.avg_overall), "evidence": "docs/checks/ac-evidence.json"})

    # ---- AC3：人为改错增量结果，全量校正恢复并写差异日志 ----
    _truncate(db)
    course3, _ = _seed(db, [5, 4, 5])
    recompute_and_store(db, OBJECT_COURSE, course3.id)
    db.commit()
    row = db.scalar(select(ReviewSummary).where(ReviewSummary.object_type == OBJECT_COURSE,
                                                  ReviewSummary.object_id == course3.id))
    correct = str(row.avg_overall)
    row.avg_overall = Decimal("1.0")
    row.visible_count = 99
    db.commit()
    db.close()
    report = run_daily_recalc()
    db = factory()
    fixed = db.scalar(select(ReviewSummary).where(ReviewSummary.object_type == OBJECT_COURSE,
                                                   ReviewSummary.object_id == course3.id))
    db.refresh(fixed)
    evidence.append({"ac": "AC3", "item": "daily_full_recalc_fixes_drift", "correct_value": correct,
                     "corrupted_to": "1.0", "restored_to": str(fixed.avg_overall),
                     "drifted_rows": report["drifted_rows"], "diff_count": len(report["diffs"]),
                     "diff_log": report.get("log_path", ""), "evidence": "docs/checks/" + Path(report.get("log_path", "")).name})
    db.close()

    out = CHECKS / "ac-evidence.json"
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
