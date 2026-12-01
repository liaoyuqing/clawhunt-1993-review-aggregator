"""SQLAlchemy 2.0 模型：源表（课程/课期/评价）与两张汇总表。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """统一基类：七字段里除 id 之外的公共列在此声明一次。"""


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OrgSiteMixin:
    """业务表统一 org_id / site_id；服务端缺省随机 UUID，测试可显式指定。"""

    org_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    )
    site_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    )


class Course(Base, OrgSiteMixin, TimestampMixin):
    __tablename__ = "acad_course"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)

    sessions: Mapped[list["CourseSession"]] = relationship(back_populates="course")

    __table_args__ = (UniqueConstraint("org_id", "code", name="uq_acad_course_org_code"),)


class CourseSession(Base, OrgSiteMixin, TimestampMixin):
    """课期：讲师归属的唯一真源，lead 与 co 都可能带多个。"""

    __tablename__ = "acad_session"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("acad_course.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    lead_instructor_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    co_instructor_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    course: Mapped[Course] = relationship(back_populates="sessions")
    reviews: Mapped[list["Review"]] = relationship(back_populates="session")

    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_acad_session_org_code"),
        Index("ix_acad_session_course", "course_id"),
        Index("ix_acad_session_lead", "lead_instructor_id"),
    )


class Review(Base, OrgSiteMixin, TimestampMixin):
    """评价源表：四维评分 + 预设短语标签 + 状态机（只有 visible 参与聚合）。"""

    __tablename__ = "acad_review"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("acad_course.id", ondelete="CASCADE"), nullable=False
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("acad_session.id", ondelete="CASCADE"), nullable=False
    )
    member_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="visible")
    overall_rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    content_rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    instructor_rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    organization_rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    session: Mapped[CourseSession] = relationship(back_populates="reviews")

    __table_args__ = (
        CheckConstraint("overall_rating BETWEEN 1 AND 5", name="ck_acad_review_overall_range"),
        CheckConstraint("content_rating BETWEEN 1 AND 5", name="ck_acad_review_content_range"),
        CheckConstraint("instructor_rating BETWEEN 1 AND 5", name="ck_acad_review_instructor_range"),
        CheckConstraint(
            "organization_rating BETWEEN 1 AND 5", name="ck_acad_review_organization_range"
        ),
        CheckConstraint(
            "status IN ('visible', 'hidden', 'removed')", name="ck_acad_review_status"
        ),
        Index("ix_acad_review_course_status", "course_id", "status"),
        Index("ix_acad_review_session_status", "session_id", "status"),
    )


class ReviewSummary(Base, OrgSiteMixin, TimestampMixin):
    """acad_review_summary：每 (org_id, site_id, object_type, object_id) 一行，增量重算走 UPSERT。"""

    __tablename__ = "acad_review_summary"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    object_type: Mapped[str] = mapped_column(String(16), nullable=False)
    object_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    visible_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    avg_overall: Mapped[Decimal | None] = mapped_column(Numeric(3, 1), nullable=True)
    avg_content: Mapped[Decimal | None] = mapped_column(Numeric(3, 1), nullable=True)
    avg_instructor: Mapped[Decimal | None] = mapped_column(Numeric(3, 1), nullable=True)
    avg_organization: Mapped[Decimal | None] = mapped_column(Numeric(3, 1), nullable=True)
    distribution: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    top_tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    __table_args__ = (
        # 唯一键带租户：同一 object_id 在不同租户下互不覆盖（对象 UUID 虽全局唯一，但不把正确性押在这一点上）
        UniqueConstraint(
            "org_id", "site_id", "object_type", "object_id", name="uq_acad_review_summary_object"
        ),
        CheckConstraint(
            "object_type IN ('course', 'session', 'instructor')",
            name="ck_acad_review_summary_object_type",
        ),
        Index("ix_acad_review_summary_type", "object_type"),
        Index("ix_acad_review_summary_tenant", "org_id", "site_id", "object_type"),
    )


class RecalcDiff(Base, OrgSiteMixin, TimestampMixin):
    """每日全量校正的差异日志：字段级 old/new + 同一批次的 run_id。"""

    __tablename__ = "acad_review_recalc_diff"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    run_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    object_type: Mapped[str] = mapped_column(String(16), nullable=False)
    object_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    field_name: Mapped[str] = mapped_column(String(32), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_acad_recalc_diff_run", "run_id"),)


def utcnow() -> datetime:
    """带时区的当前时间，供同步入口显式写 created_at/updated_at 使用。"""
    return datetime.now(tz=UTC)
