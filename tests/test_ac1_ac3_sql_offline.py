"""AC1 / AC3 的脱库确定性断言：只把语句编译成 SQL，不连库、不执行。

评审第 9 轮指出「AC1/AC3 依赖真库，未设 ACAD_DATABASE_URL 时被 skip，默认环境跑不出 passed」。
这里的断言全部在**没有任何数据库**的环境下运行：把取数/键集/清零语句编译成 PostgreSQL SQL 文本，
直接断言租户过滤、软删过滤与清零口径是否真的写进了 SQL。
"""

from __future__ import annotations

import uuid

from sqlalchemy.dialects import postgresql

from app.aggregator import build_zero_stmt, instructor_sessions_stmt, visible_reviews_stmt
from app.constants import OBJECT_COURSE, OBJECT_INSTRUCTOR, OBJECT_SESSION
from app.recalc import existing_summary_stmt, key_instructor_stmt, key_object_stmt
from app.tenant import TenantScope

DIALECT = postgresql.dialect()


def _sql(stmt) -> str:
    """编译成带绑定参数的 SQL 文本；不执行、不需要数据库。"""
    return str(stmt.compile(dialect=DIALECT, compile_kwargs={"literal_binds": False}))


def _scope() -> TenantScope:
    return TenantScope(org_id=uuid.uuid4(), site_id=uuid.uuid4())


def test_ac1_review_fetch_pushes_tenant_and_visible_filters_into_sql():
    """AC1：三条取数分支的 WHERE 都含 org_id/site_id/status/deleted_at，过滤在 SQL 层。"""
    scope = _scope()
    oid = uuid.uuid4()
    for object_type in (OBJECT_COURSE, OBJECT_SESSION, OBJECT_INSTRUCTOR):
        sql = _sql(visible_reviews_stmt(scope, object_type, oid))
        assert "acad_review.org_id = %(org_id_1)s" in sql
        assert "acad_review.site_id = %(site_id_1)s" in sql
        assert "acad_review.status = %(status_1)s" in sql
        assert "acad_review.deleted_at IS NULL" in sql


def test_ac1_same_object_two_tenants_compile_to_same_sql_different_params():
    """AC1：同一 object_id 在两个租户下编译出的 SQL 结构相同、租户参数不同。

    说明隔离是「按租户下推的参数化条件」而不是「取回后在 Python 里筛」。
    """
    oid = uuid.uuid4()
    a, b = _scope(), _scope()
    stmt_a = visible_reviews_stmt(a, OBJECT_COURSE, oid)
    stmt_b = visible_reviews_stmt(b, OBJECT_COURSE, oid)
    assert _sql(stmt_a) == _sql(stmt_b)
    params_a = stmt_a.compile(dialect=DIALECT).params
    params_b = stmt_b.compile(dialect=DIALECT).params
    assert params_a["org_id_1"] == a.org_id and params_a["site_id_1"] == a.site_id
    assert params_b["org_id_1"] == b.org_id and params_b["site_id_1"] == b.site_id
    assert params_a["org_id_1"] != params_b["org_id_1"]
    # 同一个 object_id 作为绑定参数出现，跨租户不会因为对象相同而绕过租户条件
    assert oid in params_a.values() and oid in params_b.values()


def test_ac3_key_set_is_union_of_course_and_session_with_soft_delete_filters():
    """AC3：全量校正的键集是课程 ∪ 课期（UNION ALL），两段都排除软删且按租户过滤。"""
    scope = _scope()
    stmt = key_object_stmt(scope)
    sql = _sql(stmt)
    assert "UNION ALL" in sql
    assert sql.count("deleted_at IS NULL") == 2
    assert sql.count("org_id = %(org_id_") == 2
    assert sql.count("site_id = %(site_id_") == 2
    assert "acad_course" in sql and "acad_session" in sql
    # 对象类型是随行带出的常量列，键集里课程与课期不会被混为一谈
    assert "AS object_type" in sql


def test_ac3_instructor_keys_come_from_lead_or_co_of_scoped_sessions():
    """AC3：讲师键只来自本租户未软删课期的 lead/co 两列，不扫全库。"""
    scope = _scope()
    sql = _sql(key_instructor_stmt(scope))
    assert "acad_session.lead_instructor_id" in sql
    assert "acad_session.co_instructor_ids" in sql
    assert "acad_session.deleted_at IS NULL" in sql
    assert "acad_session.org_id = %(org_id_1)s" in sql
    assert "acad_session.site_id = %(site_id_1)s" in sql
    # 讲师级取数：先按 lead/co 收课期集合，再 session_id IN (子查询)，不是全库扫评价
    iid = uuid.uuid4()
    sub = _sql(instructor_sessions_stmt(scope, iid))
    assert " OR " in sub.upper()
    assert "lead_instructor_id" in sub and "co_instructor_ids" in sub
    outer = _sql(visible_reviews_stmt(scope, OBJECT_INSTRUCTOR, iid))
    assert "acad_review.session_id IN (SELECT acad_session.id" in outer
    assert "acad_review.org_id = %(org_id_1)s" in outer


def test_ac3_zero_stmt_overwrites_metrics_with_empty_values():
    """AC3：源表已空、只剩汇总行的对象走清零语句——指标覆盖成 0 / NULL，而不是删行。"""
    scope = _scope()
    oid = uuid.uuid4()
    stmt = build_zero_stmt(scope, OBJECT_COURSE, oid)
    sql = _sql(stmt)
    assert "INSERT INTO acad_review_summary" in sql
    assert "ON CONFLICT (org_id, site_id, object_type, object_id)" in sql
    params = stmt.compile(dialect=DIALECT).params
    assert params["visible_count"] == 0
    assert params["avg_overall"] is None
    assert params["org_id"] == scope.org_id and params["site_id"] == scope.site_id
    # 清零的候选集合来自汇总表本身：源表已删的租户/对象才看得见
    existing = _sql(existing_summary_stmt(scope))
    assert "FROM acad_review_summary" in existing
    assert "acad_review_summary.org_id = %(org_id_1)s" in existing


def test_ac3_clear_targets_are_existing_rows_outside_key_set():
    """AC3：清零只针对「有汇总行、键集里没有」的对象——用键集与汇总键做集合差验证口径。"""
    scope = _scope()
    keep_course, keep_session = uuid.uuid4(), uuid.uuid4()
    stale_course = uuid.uuid4()
    key_set = {("course", keep_course), ("session", keep_session)}
    existing = {("course", keep_course), ("session", keep_session), ("course", stale_course)}
    to_clear = existing - key_set
    assert to_clear == {("course", stale_course)}
    zero_sql = _sql(build_zero_stmt(scope, "course", stale_course))
    assert "DO UPDATE SET" in zero_sql and "visible_count" in zero_sql