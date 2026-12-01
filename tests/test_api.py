"""内部查询接口：正常命中、非法 object_type 422、对象不存在 404。"""

import uuid

from fastapi.testclient import TestClient

from app.aggregator import recompute_and_store
from app.api import app, get_session
from app.constants import OBJECT_COURSE


def _client(session):
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def test_get_summary_ok(session, seeded):
    course = seeded["course"]
    recompute_and_store(session, OBJECT_COURSE, course.id)
    session.commit()
    client = _client(session)
    resp = client.get(f"/api/internal/academy/review-summary/course/{course.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["visible_count"] == 3
    assert body["avg_overall"] == "4.7"
    assert body["distribution"]["5"] == 2


def test_invalid_object_type_422(session):
    client = _client(session)
    resp = client.get(f"/api/internal/academy/review-summary/banana/{uuid.uuid4()}")
    assert resp.status_code == 422


def test_missing_object_404(session):
    client = _client(session)
    resp = client.get(f"/api/internal/academy/review-summary/course/{uuid.uuid4()}")
    assert resp.status_code == 404


def test_invalid_uuid_422(session):
    client = _client(session)
    resp = client.get("/api/internal/academy/review-summary/course/not-a-uuid")
    assert resp.status_code == 422
