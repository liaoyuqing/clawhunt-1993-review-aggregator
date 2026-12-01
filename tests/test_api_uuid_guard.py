"""object_id 与租户头先做 UUID 收敛：非法值 422，且既不建会话也不发 SQL（含注入形态）。"""

import uuid
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.api import app, get_session


QUOTED_PAYLOAD = "1%27%20or%20%271%27%3D%271"
INJECTION_SHAPED = [
    "not-a-uuid",
    "abc",
    "1",
    QUOTED_PAYLOAD,
    "%27%3B%20DROP%20TABLE%20acad_review_summary%3B--",
    "11111111-1111-4111-8111-11111111111z",
]


def _headers(scope):
    return {"X-Org-Id": str(scope.org_id), "X-Site-Id": str(scope.site_id)}


@pytest.mark.parametrize("raw_object_id", INJECTION_SHAPED)
def test_illegal_object_id_is_422_without_opening_a_session(raw_object_id):
    """422 发生在解析阶段：会话依赖根本没被求值，故一行 SQL 也无从发起（不需数据库）。"""
    opened: list[int] = []

    def _forbidden_session():
        opened.append(1)
        raise AssertionError("非法 object_id 不应创建数据库会话")

    app.dependency_overrides[get_session] = _forbidden_session
    try:
        resp = TestClient(app).get(
            f"/api/internal/academy/review-summary/course/{raw_object_id}",
            headers={
                "X-Org-Id": "11111111-1111-4111-8111-111111111111",
                "X-Site-Id": "22222222-2222-4222-8222-222222222222",
            },
        )
    finally:
        app.dependency_overrides.pop(get_session, None)
    assert resp.status_code == 422
    assert resp.json()["detail"] == "object_id 不是合法 UUID"
    assert opened == [], "解析失败时不应创建会话（更不该发 SQL）"


@pytest.mark.parametrize(
    "raw_org, raw_site",
    [
        (QUOTED_PAYLOAD, "22222222-2222-4222-8222-222222222222"),
        ("11111111-1111-4111-8111-111111111111", "abc"),
    ],
)
def test_illegal_tenant_headers_are_422_without_opening_a_session(raw_org, raw_site):
    """org_id / site_id 同样是结构化 id：非法即 422，会话依赖不求值。"""
    opened: list[int] = []

    def _forbidden_session():
        opened.append(1)
        raise AssertionError("非法租户头不应创建数据库会话")

    app.dependency_overrides[get_session] = _forbidden_session
    try:
        resp = TestClient(app).get(
            f"/api/internal/academy/review-summary/course/{uuid.uuid4()}",
            headers={"X-Org-Id": raw_org, "X-Site-Id": raw_site},
        )
    finally:
        app.dependency_overrides.pop(get_session, None)
    assert resp.status_code == 422
    assert opened == []


class SqlCounter:
    """真库口径：挂 before_cursor_execute 记录真实发出的 SQL 文本。"""

    def __init__(self, session):
        self.bind = session.get_bind()
        self.statements: list[str] = []
        event.listen(self.bind, "before_cursor_execute", self._record)

    def _record(self, conn, cursor, statement, parameters, context, executemany):
        self.statements.append(statement)

    def stop(self):
        event.remove(self.bind, "before_cursor_execute", self._record)


def test_illegal_object_id_emits_zero_sql(session, scope):
    """真库下再证一次：非法 object_id 期间 before_cursor_execute 一次都没触发。"""
    app.dependency_overrides[get_session] = lambda: session
    counter = SqlCounter(session)
    try:
        resp = TestClient(app).get(
            f"/api/internal/academy/review-summary/course/{QUOTED_PAYLOAD}",
            headers=_headers(scope),
        )
    finally:
        counter.stop()
        app.dependency_overrides.pop(get_session, None)
    assert resp.status_code == 422
    assert counter.statements == [], f"实际发出 {len(counter.statements)} 条 SQL"


def test_legal_uuid_still_reaches_the_query_and_404s(session, scope):
    """反证：合法 UUID 必须真的发出 SQL（证明上面的零计数不是恒为 0 的空断言）。"""
    app.dependency_overrides[get_session] = lambda: session
    counter = SqlCounter(session)
    try:
        resp = TestClient(app).get(
            f"/api/internal/academy/review-summary/course/{uuid.uuid4()}",
            headers=_headers(scope),
        )
    finally:
        counter.stop()
        app.dependency_overrides.pop(get_session, None)
    assert resp.status_code == 404
    assert len(counter.statements) == 1
    assert "acad_review_summary" in counter.statements[0]


def test_object_id_never_interpolated_into_sql_text(session, scope):
    """调用方原文不进 SQL 文本：id 以绑定参数进入，而非字符串拼接。"""
    app.dependency_overrides[get_session] = lambda: session
    counter = SqlCounter(session)
    marker = "zz-9f3c-injection"
    try:
        resp = TestClient(app).get(
            f"/api/internal/academy/review-summary/course/{quote(marker)}",
            headers=_headers(scope),
        )
    finally:
        counter.stop()
        app.dependency_overrides.pop(get_session, None)
    assert resp.status_code == 422
    assert counter.statements == []
    assert all(marker not in stmt for stmt in counter.statements)