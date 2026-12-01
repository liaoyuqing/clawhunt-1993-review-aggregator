"""测试夹具：在隔离 schema 里建表，用例间互不污染；连接串只从环境变量取。"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models import Base


def _base_url() -> str:
    url = os.environ.get("ACAD_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("ACAD_DATABASE_URL 未设置，跳过真库用例")
    return url


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(_base_url(), pool_pre_ping=True, future=True)
    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine):
    schema = "t_" + uuid.uuid4().hex[:12]
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        conn.execute(text(f'SET search_path TO "{schema}"'))
        Base.metadata.create_all(bind=conn)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    db = factory()
    db.execute(text(f'SET search_path TO "{schema}"'))
    try:
        yield db
    finally:
        db.rollback()
        db.close()
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


@pytest.fixture()
def seeded(session):
    """一个课程 + 两个课期 + 四条 visible 评价（含一条 5 星）。"""
    from app.models import Course, CourseSession, Review

    course = Course(code="C-001", title="虚构课程A")
    session.add(course)
    session.flush()
    lead = uuid.uuid4()
    co = uuid.uuid4()
    s1 = CourseSession(course_id=course.id, code="S-001", title="课期一", lead_instructor_id=lead, co_instructor_ids=[str(co)])
    s2 = CourseSession(course_id=course.id, code="S-002", title="课期二", lead_instructor_id=lead, co_instructor_ids=[])
    session.add_all([s1, s2])
    session.flush()
    reviews = [
        Review(course_id=course.id, session_id=s1.id, member_ref="m1", status="visible", overall_rating=5, content_rating=5, instructor_rating=5, organization_rating=5, tags=["内容实用", "讲师专业"]),
        Review(course_id=course.id, session_id=s1.id, member_ref="m2", status="visible", overall_rating=4, content_rating=4, instructor_rating=5, organization_rating=4, tags=["内容实用"]),
        Review(course_id=course.id, session_id=s2.id, member_ref="m3", status="visible", overall_rating=5, content_rating=4, instructor_rating=5, organization_rating=5, tags=["组织有序"]),
        Review(course_id=course.id, session_id=s2.id, member_ref="m4", status="hidden", overall_rating=1, content_rating=1, instructor_rating=1, organization_rating=1, tags=[]),
    ]
    session.add_all(reviews)
    session.commit()
    return {"course": course, "s1": s1, "s2": s2, "lead": lead, "co": co, "reviews": reviews}
