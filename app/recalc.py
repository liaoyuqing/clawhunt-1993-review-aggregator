"""每日全量校正：全量重算 -> 与现有汇总逐字段比对 -> 以全量为准覆盖并写差异日志。"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.aggregator import SummaryData, compute_summary, upsert_summary
from app.constants import (
    AVG_COLUMNS,
    OBJECT_COURSE,
    OBJECT_INSTRUCTOR,
    OBJECT_SESSION,
    SUMMARY_COMPARABLE_FIELDS,
)
from app.models import Course, CourseSession, RecalcDiff, ReviewSummary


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


def _target_keys(session: OrmSession) -> list[tuple[str, uuid.UUID]]:
    keys: list[tuple[str, uuid.UUID]] = []
    for cid in session.scalars(select(Course.id)).all():
        keys.append((OBJECT_COURSE, cid))
    instructor_ids: set[uuid.UUID] = set()
    for sid, lead, co in session.execute(
        select(CourseSession.id, CourseSession.lead_instructor_id, CourseSession.co_instructor_ids)
    ).all():
        keys.append((OBJECT_SESSION, sid))
        if lead is not None:
            instructor_ids.add(lead)
        for raw in co or []:
            try:
                instructor_ids.add(uuid.UUID(str(raw)))
            except ValueError:
                continue
    for iid in sorted(instructor_ids, key=str):
        keys.append((OBJECT_INSTRUCTOR, iid))
    return keys


def run_full_recalc(session: OrmSession, run_id: uuid.UUID | None = None) -> RecalcReport:
    """全量校正主流程；可直接被测试调用，也可由每日定时入口调用。"""
    report = RecalcReport(run_id=run_id or uuid.uuid4())
    existing = {
        (row.object_type, row.object_id): row
        for row in session.scalars(select(ReviewSummary)).all()
    }
    keys = _target_keys(session)
    # 现有汇总里有、但源表已无对应对象的，也要重算成空值（清零），避免残留脏汇总
    seen = set(keys)
    for key in existing:
        if key not in seen:
            keys.append(key)
    seen_drifted: set[tuple[str, uuid.UUID]] = set()
    for object_type, object_id in keys:
        report.checked += 1
        fresh = compute_summary(session, object_type, object_id)
        row = existing.get((object_type, object_id))
        fresh_pairs = _field_pairs(fresh)
        if row is None:
            upsert_summary(session, object_type, object_id, fresh)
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
            # 不一致时以全量结果为准覆盖
            upsert_summary(session, object_type, object_id, fresh)
            seen_drifted.add((object_type, object_id))
    report.drifted_rows = len(seen_drifted)
    session.flush()
    return report
