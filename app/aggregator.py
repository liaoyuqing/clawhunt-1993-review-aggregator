"""ReviewAggregator：课程/课期/讲师三级汇总的纯计算 + UPSERT 落库。"""

from __future__ import annotations

import uuid
from collections import Counter
from decimal import Decimal
from typing import Iterable

from sqlalchemy import or_, select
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
from app.models import CourseSession, Review, ReviewSummary
from app.rounding import round_half_up_1dp
from app.tenant import TenantScope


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


def visible_reviews_stmt(scope: TenantScope, object_type: str, object_id: uuid.UUID):
    """构造「该对象应计入汇总的 visible 评价」查询（只构造不执行，便于脱库断言过滤条件）。

    三个分支共享同一个 base：status=visible、deleted_at 为空、org_id/site_id 等值。
    讲师分支先把该讲师的 lead/co 课期收成集合（_sessions_for_instructor 内去重），
    再按 session_id IN (...) 取评价——不是全库扫，也不会因为一次课期 lead+co 同人而重复计入。
    """
    base = select(Review).where(
        Review.status == STATUS_VISIBLE,
        Review.deleted_at.is_(None),
        Review.org_id == scope.org_id,
        Review.site_id == scope.site_id,
    )
    if object_type == OBJECT_COURSE:
        return base.where(Review.course_id == object_id)
    if object_type == OBJECT_SESSION:
        return base.where(Review.session_id == object_id)
    if object_type == OBJECT_INSTRUCTOR:
        return base.where(
            Review.session_id.in_(instructor_sessions_stmt(scope, object_id))
        )
    raise ValueError(f"未知的 object_type: {object_type}")


def _visible_reviews_for(
    session: OrmSession, scope: TenantScope, object_type: str, object_id: uuid.UUID
) -> list[Review]:
    """执行 visible_reviews_stmt()；租户过滤在 SQL 层，别的租户读不到一行。"""
    return list(session.scalars(visible_reviews_stmt(scope, object_type, object_id)))


def instructor_sessions_stmt(scope: TenantScope, instructor_id: uuid.UUID):
    """该讲师在本租户内担任 lead **或** co 的课期 id（只构造不执行）。

    lead/co 用一次 OR 查询下推到 SQL，不把全租户课期取回 Python 再筛；
    deleted_at 为空、org_id/site_id 等值都在 WHERE 里。
    """
    return select(CourseSession.id).where(
        or_(
            CourseSession.lead_instructor_id == instructor_id,
            CourseSession.co_instructor_ids.contains([str(instructor_id)]),
        ),
        CourseSession.deleted_at.is_(None),
        CourseSession.org_id == scope.org_id,
        CourseSession.site_id == scope.site_id,
    )


def _sessions_for_instructor(
    session: OrmSession, scope: TenantScope, instructor_id: uuid.UUID
) -> list[uuid.UUID]:
    """返回该讲师在本租户内担任 lead 或 co 的所有课期 id（set 去重，评价不会重复计入）。"""
    ids = session.scalars(instructor_sessions_stmt(scope, instructor_id)).all()
    return sorted(set(ids), key=str)


def compute_summary(
    session: OrmSession, scope: TenantScope, object_type: str, object_id: uuid.UUID
) -> SummaryData:
    return summarize(_visible_reviews_for(session, scope, object_type, object_id))


UPSERT_CONFLICT_COLUMNS = ("org_id", "site_id", "object_type", "object_id")


def build_upsert_stmt(
    scope: TenantScope,
    object_type: str,
    object_id: uuid.UUID,
    data: SummaryData,
):
    """构造 UPSERT 语句但不执行：让冲突键与更新列可以脱库断言（tests/test_upsert_sql_offline.py）。

    冲突键是四元组 (org_id, site_id, object_type, object_id)——租户进键，同一 object_id 在不同
    租户下各成一行；冲突时只覆盖指标列，租户列与对象列不参与 SET，故覆盖不会把行搬到别的租户。
    """
    if object_type not in OBJECT_TYPES:
        raise ValueError(f"未知的 object_type: {object_type}")
    values = {
        "org_id": scope.org_id,
        "site_id": scope.site_id,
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
    update_cols = {
        k: getattr(stmt.excluded, k)
        for k in values
        if k not in UPSERT_CONFLICT_COLUMNS
    }
    return stmt.on_conflict_do_update(
        index_elements=list(UPSERT_CONFLICT_COLUMNS), set_=update_cols
    )


def build_zero_stmt(scope: TenantScope, object_type: str, object_id: uuid.UUID):
    """「清零」语句：把一个对象的汇总写成 0 条可见评价、四维均分 NULL（只构造不执行）。

    全量校正里源表已空、只剩汇总行的对象走这条：不是删行，而是把残留指标覆盖成空值，
    这样前端读到的仍是「无评价」而不是旧分数。
    """
    return build_upsert_stmt(scope, object_type, object_id, SummaryData())


def upsert_summary(
    session: OrmSession,
    scope: TenantScope,
    object_type: str,
    object_id: uuid.UUID,
    data: SummaryData,
) -> None:
    """按 (org_id, site_id, object_type, object_id) 唯一键 UPSERT：增量重算是覆盖，不是追加。

    org_id/site_id 显式写入（不再依赖数据库 server_default），保证汇总行的租户字段与源对象一致。
    """
    session.execute(build_upsert_stmt(scope, object_type, object_id, data))


def recompute_and_store(
    session: OrmSession, scope: TenantScope, object_type: str, object_id: uuid.UUID
) -> SummaryData:
    data = compute_summary(session, scope, object_type, object_id)
    upsert_summary(session, scope, object_type, object_id, data)
    return data


def instructors_for_session(
    session: OrmSession, scope: TenantScope, session_id: uuid.UUID
) -> set[uuid.UUID]:
    """一次课期涉及的讲师 id 集合（lead + co）；课期不属于该租户时返回空集。"""
    row = session.get(CourseSession, session_id)
    if row is not None and (row.org_id, row.site_id) != scope.as_tuple():
        return set()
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
