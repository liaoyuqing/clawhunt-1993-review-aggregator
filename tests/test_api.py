"""内部查询接口：命中、非法 object_type 422、不存在 404、租户头缺失/非法 422。"""

import uuid

from fastapi.testclient import TestClient

from app.aggregator import recompute_and_store
from app.api import app, get_session
from app.constants import OBJECT_COURSE


def _client(session):
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def _headers(scope):
    return {"X-Org-Id": str(scope.org_id), "X-Site-Id": str(scope.site_id)}


def test_get_summary_ok(session, scope, seeded):
    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    client = _client(session)
    resp = client.get(
        f"/api/internal/academy/review-summary/course/{course.id}", headers=_headers(scope)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["visible_count"] == 3
    assert body["avg_overall"] == "4.7"
    assert body["distribution"]["5"] == 2
    assert body["org_id"] == str(scope.org_id)


def test_invalid_object_type_422(session, scope):
    client = _client(session)
    resp = client.get(
        f"/api/internal/academy/review-summary/banana/{uuid.uuid4()}", headers=_headers(scope)
    )
    assert resp.status_code == 422


def test_missing_object_404(session, scope):
    client = _client(session)
    resp = client.get(
        f"/api/internal/academy/review-summary/course/{uuid.uuid4()}", headers=_headers(scope)
    )
    assert resp.status_code == 404


def test_invalid_uuid_422(session, scope):
    client = _client(session)
    resp = client.get(
        "/api/internal/academy/review-summary/course/not-a-uuid", headers=_headers(scope)
    )
    assert resp.status_code == 422


def test_missing_tenant_headers_422(session, seeded):
    course = seeded["course"]
    client = _client(session)
    # 不带任何租户头：内部接口一律拒绝，绝不回退到「全部租户」
    resp = client.get(f"/api/internal/academy/review-summary/course/{course.id}")
    assert resp.status_code == 422
    assert "X-Org-Id" in resp.json()["detail"]


def test_invalid_tenant_header_422(session, scope, seeded):
    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    client = _client(session)
    resp = client.get(
        f"/api/internal/academy/review-summary/course/{course.id}",
        headers={"X-Org-Id": "not-a-uuid", "X-Site-Id": str(scope.site_id)},
    )
    assert resp.status_code == 422
    assert "X-Org-Id" in resp.json()["detail"]


def test_other_tenant_sees_404(session, scope, other_scope, seeded):
    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    client = _client(session)
    # 同一 object_id、换一个租户头：不泄露存在性，返回 404
    resp = client.get(
        f"/api/internal/academy/review-summary/course/{course.id}", headers=_headers(other_scope)
    )
    assert resp.status_code == 404
