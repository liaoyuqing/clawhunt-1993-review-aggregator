"""内部查询接口：命中、非法 object_type 422、不存在 404、租户头缺失/非法 422。"""

import time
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


def _signed(scope, secret: str, ts: int, org: str | None = None) -> dict[str, str]:
    """带时间戳的签名头；org 可替换用来测「签名绑定租户」。"""
    from app.api import expected_signature

    headers = dict(_headers(scope))
    headers["X-Internal-Ts"] = str(ts)
    headers["X-Internal-Signature"] = expected_signature(
        secret, org or str(scope.org_id), str(scope.site_id), ts
    )
    return headers


def test_internal_signature_enforced_when_secret_configured(session, scope, seeded, monkeypatch):
    """配了共享密钥后，明文租户头不够：必须再带绑定租户与时间戳的 HMAC，否则 401。"""
    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    monkeypatch.setenv("ACAD_INTERNAL_SECRET", "test-secret")
    client = _client(session)
    url = f"/api/internal/academy/review-summary/course/{course.id}"
    now = int(time.time())

    # 只有租户头、没有签名：拒绝（fail-closed，不降级成匿名放行）
    assert client.get(url, headers=_headers(scope)).status_code == 401
    # 签名不对：拒绝
    wrong = _signed(scope, "test-secret", now)
    wrong["X-Internal-Signature"] = "0" * 64
    assert client.get(url, headers=wrong).status_code == 401
    # 正确签名 + 新鲜时间戳：放行
    assert client.get(url, headers=_signed(scope, "test-secret", now)).status_code == 200
    # 签名绑定租户：换成另一个租户的签名不能读到本租户数据
    other = _signed(scope, "test-secret", now, org=str(uuid.uuid4()))
    assert client.get(url, headers=other).status_code == 401


def test_stale_signature_timestamp_rejected(session, scope, seeded, monkeypatch):
    """时间戳超出容忍窗口即拒绝：拿到旧请求的签名也不能无限期重放。"""
    from app.api import SIGNATURE_TOLERANCE_SECONDS

    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    monkeypatch.setenv("ACAD_INTERNAL_SECRET", "test-secret")
    client = _client(session)
    url = f"/api/internal/academy/review-summary/course/{course.id}"
    now = int(time.time())

    stale = now - SIGNATURE_TOLERANCE_SECONDS - 5
    assert client.get(url, headers=_signed(scope, "test-secret", stale)).status_code == 401
    # 未来时间戳同样在窗口外：防止用远期 ts 换取长效签名
    future = now + SIGNATURE_TOLERANCE_SECONDS + 5
    assert client.get(url, headers=_signed(scope, "test-secret", future)).status_code == 401
    # 缺 ts 头：拒绝
    no_ts = dict(_headers(scope))
    no_ts["X-Internal-Signature"] = _signed(scope, "test-secret", now)["X-Internal-Signature"]
    assert client.get(url, headers=no_ts).status_code == 401
    # 窗口内的 ts：放行
    assert client.get(url, headers=_signed(scope, "test-secret", now - 30)).status_code == 200


def test_previous_secret_accepted_during_rotation(session, scope, seeded, monkeypatch):
    """轮换期：上一把密钥签出的请求仍可用，仅当前密钥生效后并不需要停机。"""
    from app.api import expected_signature

    course = seeded["course"]
    recompute_and_store(session, scope, OBJECT_COURSE, course.id)
    session.commit()
    monkeypatch.setenv("ACAD_INTERNAL_SECRET", "new-secret")
    monkeypatch.setenv("ACAD_INTERNAL_SECRET_PREVIOUS", "old-secret")
    client = _client(session)
    url = f"/api/internal/academy/review-summary/course/{course.id}"
    now = int(time.time())

    assert client.get(url, headers=_signed(scope, "new-secret", now)).status_code == 200
    assert client.get(url, headers=_signed(scope, "old-secret", now)).status_code == 200
    # 既不是当前也不是上一把：仍然拒绝
    assert client.get(url, headers=_signed(scope, "third-secret", now)).status_code == 401
    # 只配当前密钥时，旧密钥立刻失效
    monkeypatch.delenv("ACAD_INTERNAL_SECRET_PREVIOUS")
    assert client.get(url, headers=_signed(scope, "old-secret", now)).status_code == 401
    assert expected_signature("new-secret", str(scope.org_id), str(scope.site_id), now)
