"""ReviewAggregator：课程/课期/讲师三级汇总的纯计算 + UPSERT 落库。"""

from __future__ import annotations

import uuid
from collections import Counter
from decimal import Decimal
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session as OrmSession

from app.constants import (
    OBJECT_COURSE,
    OBJECT_INSTRUCTOR,
    OBJECT_SESSION,
    OBJECT_TYPES,
    PRESET_TAGS,
    RATING_FIELDS,
    STATUS_VISIBLE,
)
from app.models import Course, CourseSession, Review, ReviewSummary
from app.rounding import round_half_up_1dp


class SummaryData:
    """一个对象的计算结果；与 ORM 解耦，便于纯函数单测。"""

    __slots__ = (
        "visible_count",
        "avg_overall",
        "avg_content",
        "avg_instructor",
        "avg_organization",
        "distribution",
        "top_tags",
    )

    def __init__(self) -> None:
        self.visible_count = 0
        self.avg_overall: Decimal | None = None
        self.avg_content: Decimal | None = None
        self.avg_instructor: Decimal | None = None
        self.avg_organization: Decimal | None = None
        self.distribution: dict[str, int] = {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0}
        self.top_tags: list[str] = []

    def as_dict(self) -> dict[str, object]:
        return {
            "visible_count": self.visible_count,
            "avg_overall": self.avg_overall,
            "avg_content": self.avg_content,
            "avg_instructor": self.avg_instructor,
            "avg_organization": self.avg_organization,
            "distribution": self.distribution,
            "top_tags": self.top_tags,
        }


def summarize(ratings: Iterable[Review]) -> SummaryData:
    """把一组（已筛成 visible 的）评价聚合成一个 SummaryData。"""
    rows = list(ratings)
    data = SummaryData()
    data.visible_count = len(rows)
    if not rows:
        return data
    totals: dict[str, int] = {name: 0 for name, _ in RATING_FIELDS}
    tag_counter: Counter[str] = Counter()
    for r in rows:
        for avg_name, column in RATING_FIELDS:
            totals[avg_name] += getattr(r, column)
        data.distribution[str(r.overall_rating)] = data.distribution.get(str(r.overall_rating), 0) + 1
        for tag in r.tags or []:
            if tag in PRESET_TAGS:
                tag_counter[tag] += 1
    n = data.visible_count
    for avg_name, _ in RATING_FIELDS:
        setattr(data, avg_name, round_half_up_1dp(totals[avg_name], n))
    order = {tag: i for i, tag in enumerate(PRESET_TAGS)}
    ranked = sorted(tag_counter.items(), key=lambda kv: (-kv[1], order[kv[0]]))
    data.top_tags = [tag for tag, _ in ranked[:5]]
    return data


def _visible_reviews_for(session: OrmSession, object_type: str, object_id: uuid.UUID) -> list[Review]:
    """按对象类型取应计入的 visible 评价；讲师级按 lead/co 课期去重后归集。"""
    base = select(Review).where(Review.status == STATUS_VISIBLE)
    if object_type == OBJECT_COURSE:
        return list(session.scalars(base.where(Review.course_id == object_id)))
    if object_type == OBJECT_SESSION:
        return list(session.scalars(base.where(Review.session_id == object_id)))
    if object_type == OBJECT_INSTRUCTOR:
        sessions = _sessions_for_instructor(session, object_id)
        if not sessions:
            return []
        # 讲师在同一次课期既当 lead 又当 co 只会出现一次（集合去重），评价不会重复计入
        return list(session.scalars(base.where(Review.session_id.in_(sessions))))
    raise ValueError(f"未知的 object_type: {object_type}")


def _sessions_for_instructor(session: OrmSession, instructor_id: uuid.UUID) -> list[uuid.UUID]:
    """返回该讲师担任 lead 或 co 的所有课期 id（集合去重，评价不会重复计入）。"""
    lead_ids = session.scalars(
        select(CourseSession.id).where(CourseSession.lead_instructor_id == instructor_id)
    ).all()
    co_ids: list[uuid.UUID] = []
    needle = str(instructor_id)
    for sid, co_list in session.execute(select(CourseSession.id, CourseSession.co_instructor_ids)).all():
        if co_list and needle in [str(x) for x in co_list]:
            co_ids.append(sid)
    return sorted(set(lead_ids) | set(co_ids), key=str)


def compute_summary(session: OrmSession, object_type: str, object_id: uuid.UUID) -> SummaryData:
    return summarize(_visible_reviews_for(session, object_type, object_id))


def upsert_summary(session: OrmSession, object_type: str, object_id: uuid.UUID, data: SummaryData) -> None:
    """按 (object_type, object_id) 唯一键 UPSERT：增量重算是覆盖，不是追加。"""
    if object_type not in OBJECT_TYPES:
        raise ValueError(f"未知的 object_type: {object_type}")
    values = {
        "object_type": object_type,
        "object_id": object_id,
        "visible_count": data.visible_count,
        "avg_overall": data.avg_overall,
        "avg_content": data.avg_content,
        "avg_instructor": data.avg_instructor,
        "avg_organization": data.avg_organization,
        "distribution": data.distribution,
        "top_tags": data.top_tags,
    }
    stmt = pg_insert(ReviewSummary).values(**values)
    update_cols = {k: getattr(stmt.excluded, k) for k in values if k not in ("object_type", "object_id")}
    stmt = stmt.on_conflict_do_update(
        index_elements=["object_type", "object_id"], set_=update_cols
    )
    session.execute(stmt)


def recompute_and_store(session: OrmSession, object_type: str, object_id: uuid.UUID) -> SummaryData:
    data = compute_summary(session, object_type, object_id)
    upsert_summary(session, object_type, object_id, data)
    return data


def instructors_for_session(session: OrmSession, session_id: uuid.UUID) -> set[uuid.UUID]:
    """一次课期涉及的讲师 id 集合（lead + co）。"""
    row = session.get(CourseSession, session_id)
    if row is None:
        return set()
    ids: set[uuid.UUID] = set()
    if row.lead_instructor_id is not None:
        ids.add(row.lead_instructor_id)
    for raw in row.co_instructor_ids or []:
        try:
            ids.add(uuid.UUID(str(raw)))
        except ValueError:
            continue
    return ids
