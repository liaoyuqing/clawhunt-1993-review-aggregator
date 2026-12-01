"""每日全量校正：全量重算 -> 与现有汇总逐字段比对 -> 以全量为准覆盖并写差异日志。"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import literal, select
from sqlalchemy.orm import Session as OrmSession

from app.aggregator import (
    SummaryData,
    build_zero_stmt,
    compute_summary,
    upsert_summary,
)
from app.constants import (
    AVG_COLUMNS,
    OBJECT_COURSE,
    OBJECT_INSTRUCTOR,
    OBJECT_SESSION,
    SUMMARY_COMPARABLE_FIELDS,
)
from app.models import Course, CourseSession, RecalcDiff, ReviewSummary
from app.tenant import TenantScope


@dataclass
class DiffRecord:
    object_type: str
    object_id: uuid.UUID
    field_name: str
    old_value: str | None
    new_value: str | None


@dataclass
class RecalcReport:
    run_id: uuid.UUID
    checked: int = 0
    drifted_rows: int = 0
    diffs: list[DiffRecord] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": str(self.run_id),
            "checked": self.checked,
            "drifted_rows": self.drifted_rows,
            "diffs": [
                {
                    "object_type": d.object_type,
                    "object_id": str(d.object_id),
                    "field_name": d.field_name,
                    "old_value": d.old_value,
                    "new_value": d.new_value,
                }
                for d in self.diffs
            ],
        }


def _fmt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        # 固定 1 位小数：Decimal('5.0') -> "5.0"，Decimal('4.3') -> "4.3"，避免 5.0 被写成 "5"
        return format(value.quantize(Decimal("0.1")), "f")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _field_pairs(data: SummaryData) -> dict[str, Any]:
    pairs: dict[str, Any] = {"visible_count": data.visible_count}
    for name in AVG_COLUMNS:
        pairs[name] = getattr(data, name)
    pairs["distribution"] = data.distribution
    pairs["top_tags"] = data.top_tags
    return pairs


def key_object_stmt(scope: TenantScope):
    """课程 + 课期的对象键（UNION ALL，只构造不执行）。

    两段都把 object_type 作为常量列带出，并各自带 deleted_at IS NULL 与
    org_id/site_id 等值：软删对象不进键、别的租户不进键。
    """
    return select(
        literal(OBJECT_COURSE).label("object_type"), Course.id.label("object_id")
    ).where(
        Course.deleted_at.is_(None),
        Course.org_id == scope.org_id,
        Course.site_id == scope.site_id,
    ).union_all(
        select(
            literal(OBJECT_SESSION).label("object_type"),
            CourseSession.id.label("object_id"),
        ).where(
            CourseSession.deleted_at.is_(None),
            CourseSession.org_id == scope.org_id,
            CourseSession.site_id == scope.site_id,
        )
    )


def key_instructor_stmt(scope: TenantScope):
    """课期上的 lead/co 讲师（两列同列取出，Python 侧并入 set 去重；只构造不执行）。"""
    return select(
        CourseSession.lead_instructor_id, CourseSession.co_instructor_ids
    ).where(
        CourseSession.deleted_at.is_(None),
        CourseSession.org_id == scope.org_id,
        CourseSession.site_id == scope.site_id,
    )


def existing_summary_stmt(scope: TenantScope):
    """本租户已有汇总行的对象键（只构造不执行）；源表已空的对象靠它被纳入清零。"""
    return select(ReviewSummary.object_type, ReviewSummary.object_id).where(
        ReviewSummary.org_id == scope.org_id,
        ReviewSummary.site_id == scope.site_id,
    )


def _target_keys(session: OrmSession, scope: TenantScope) -> list[tuple[str, uuid.UUID]]:
    """本租户下应存在的全部汇总对象键：课程 + 课期 + 课期涉及的讲师。

    课程/课期来自 key_object_stmt() 的 UNION ALL，讲师来自 key_instructor_stmt()；
    三处查询都带 org_id/site_id 等值条件与 deleted_at IS NULL，全量校正不会越界。
    """
    keys: list[tuple[str, uuid.UUID]] = [
        (object_type, object_id)
        for object_type, object_id in session.execute(key_object_stmt(scope)).all()
    ]
    instructor_ids: set[uuid.UUID] = set()
    for lead, co in session.execute(key_instructor_stmt(scope)).all():
        if lead is not None:
            instructor_ids.add(lead)
        for raw in co or []:
            try:
                instructor_ids.add(uuid.UUID(str(raw)))
            except ValueError:
                continue
    seen_objects = {oid for _, oid in keys}
    for iid in sorted(instructor_ids, key=str):
        if iid not in seen_objects:
            keys.append((OBJECT_INSTRUCTOR, iid))
    return keys


def _store(
    session: OrmSession,
    scope: TenantScope,
    object_type: str,
    object_id: uuid.UUID,
    fresh: SummaryData,
) -> None:
    """落库：0 条可见评价走 build_zero_stmt()（把残留指标覆盖成 0/NULL），否则写整行。"""
    if fresh.visible_count == 0:
        session.execute(build_zero_stmt(scope, object_type, object_id))
    else:
        upsert_summary(session, scope, object_type, object_id, fresh)


def run_full_recalc(
    session: OrmSession, scope: TenantScope, run_id: uuid.UUID | None = None
) -> RecalcReport:
    """单租户全量校正主流程；租户由调用方显式给定，绝不在调用内推断或跨租户遍历。"""
    report = RecalcReport(run_id=run_id or uuid.uuid4())
    existing = {
        (row.object_type, row.object_id): row
        for row in session.scalars(
            select(ReviewSummary).where(
                ReviewSummary.org_id == scope.org_id, ReviewSummary.site_id == scope.site_id
            )
        ).all()
    }
    keys = _target_keys(session, scope)
    # 现有汇总里有、但源表已无对应对象的，也要重算成空值（清零），避免残留脏汇总
    seen = set(keys)
    for key in existing:
        if key not in seen:
            keys.append(key)
    seen_drifted: set[tuple[str, uuid.UUID]] = set()
    for object_type, object_id in keys:
        report.checked += 1
        fresh = compute_summary(session, scope, object_type, object_id)
        row = existing.get((object_type, object_id))
        fresh_pairs = _field_pairs(fresh)
        if row is None:
            _store(session, scope, object_type, object_id, fresh)
            continue
        row_drifted = False
        current_pairs = {
            "visible_count": row.visible_count,
            **{name: getattr(row, name) for name in AVG_COLUMNS},
            "distribution": row.distribution,
            "top_tags": row.top_tags,
        }
        for fname in SUMMARY_COMPARABLE_FIELDS:
            if _fmt(current_pairs.get(fname)) != _fmt(fresh_pairs.get(fname)):
                record = DiffRecord(
                    object_type=object_type,
                    object_id=object_id,
                    field_name=fname,
                    old_value=_fmt(current_pairs.get(fname)),
                    new_value=_fmt(fresh_pairs.get(fname)),
                )
                report.diffs.append(record)
                session.add(
                    RecalcDiff(
                        org_id=row.org_id,
                        site_id=row.site_id,
                        run_id=report.run_id,
                        object_type=object_type,
                        object_id=object_id,
                        field_name=fname,
                        old_value=record.old_value,
                        new_value=record.new_value,
                    )
                )
                row_drifted = True
        if row_drifted:
            # 不一致时以全量结果为准覆盖（0 条可见评价的对象清零）
            _store(session, scope, object_type, object_id, fresh)
            seen_drifted.add((object_type, object_id))
    report.drifted_rows = len(seen_drifted)
    session.flush()
    return report
