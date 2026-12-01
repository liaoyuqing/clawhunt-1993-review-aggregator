"""Initial schema: course/session/review source tables + summary + recalc diff."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "acad_course",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("org_id", "code", name="uq_acad_course_org_code"),
    )
    op.create_table(
        "acad_session",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("course_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("acad_course.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("lead_instructor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("co_instructor_ids", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("org_id", "code", name="uq_acad_session_org_code"),
    )
    op.create_index("ix_acad_session_course", "acad_session", ["course_id"])
    op.create_index("ix_acad_session_lead", "acad_session", ["lead_instructor_id"])
    op.create_table(
        "acad_review",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("course_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("acad_course.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("acad_session.id", ondelete="CASCADE"), nullable=False),
        sa.Column("member_ref", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), server_default="visible", nullable=False),
        sa.Column("overall_rating", sa.SmallInteger(), nullable=False),
        sa.Column("content_rating", sa.SmallInteger(), nullable=False),
        sa.Column("instructor_rating", sa.SmallInteger(), nullable=False),
        sa.Column("organization_rating", sa.SmallInteger(), nullable=False),
        sa.Column("tags", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("overall_rating BETWEEN 1 AND 5", name="ck_acad_review_overall_range"),
        sa.CheckConstraint("content_rating BETWEEN 1 AND 5", name="ck_acad_review_content_range"),
        sa.CheckConstraint("instructor_rating BETWEEN 1 AND 5", name="ck_acad_review_instructor_range"),
        sa.CheckConstraint("organization_rating BETWEEN 1 AND 5", name="ck_acad_review_organization_range"),
        sa.CheckConstraint("status IN ('visible', 'hidden', 'removed')", name="ck_acad_review_status"),
    )
    op.create_index("ix_acad_review_course_status", "acad_review", ["course_id", "status"])
    op.create_index("ix_acad_review_session_status", "acad_review", ["session_id", "status"])
    op.create_table(
        "acad_review_summary",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("object_type", sa.String(16), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("visible_count", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("avg_overall", sa.Numeric(3, 1), nullable=True),
        sa.Column("avg_content", sa.Numeric(3, 1), nullable=True),
        sa.Column("avg_instructor", sa.Numeric(3, 1), nullable=True),
        sa.Column("avg_organization", sa.Numeric(3, 1), nullable=True),
        sa.Column("distribution", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("top_tags", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "org_id", "site_id", "object_type", "object_id", name="uq_acad_review_summary_object"
        ),
        sa.CheckConstraint("object_type IN ('course', 'session', 'instructor')", name="ck_acad_review_summary_object_type"),
    )
    op.create_index("ix_acad_review_summary_type", "acad_review_summary", ["object_type"])
    op.create_index(
        "ix_acad_review_summary_tenant",
        "acad_review_summary",
        ["org_id", "site_id", "object_type"],
    )
    op.create_table(
        "acad_review_recalc_diff",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_type", sa.String(16), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_name", sa.String(32), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_acad_recalc_diff_run", "acad_review_recalc_diff", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_acad_recalc_diff_run", table_name="acad_review_recalc_diff")
    op.drop_table("acad_review_recalc_diff")
    op.drop_index("ix_acad_review_summary_tenant", table_name="acad_review_summary")
    op.drop_index("ix_acad_review_summary_type", table_name="acad_review_summary")
    op.drop_table("acad_review_summary")
    op.drop_index("ix_acad_review_session_status", table_name="acad_review")
    op.drop_index("ix_acad_review_course_status", table_name="acad_review")
    op.drop_table("acad_review")
    op.drop_index("ix_acad_session_lead", table_name="acad_session")
    op.drop_index("ix_acad_session_course", table_name="acad_session")
    op.drop_table("acad_session")
    op.drop_table("acad_course")
